# Bộ mẫu thu evidence workflow thực địa — PREP ONLY (không chạy với người thật)

- **Task / attempt / agent:** S39-T03 / S39-T03-A1 / `S39T03Prep` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-39.md` T03 (`:23`) + yêu cầu roadmap (`:11`) + đề xuất chờ duyệt (`:13`) + OD-M5-01/02/03 (`:29-31`) + dossier T01 (`artifacts/sprint-39/workers/S39-T01-A1-dossier-pilot.md` §3–§7, BLOCKER B-01..B-12) + procedure T02 (`artifacts/sprint-39/workers/S39-T02-A1-procedure-containment.md` §2–§3, §5–§6, §8–§10) + mẫu giảm lộ S38-T02 (`artifacts/sprint-38/workers/S38-T02-A1.md`)
- **Base:** `27bd8094f1396bf2a67333f09f70a81c0422fd49` (`27bd809`, S39-T02)
- **Trạng thái:** **PREP ONLY — NO-GO cho live.** Bộ mẫu này soạn sẵn để duyệt. Không người thật nào được dùng các form dưới đây tại attempt này; không dữ liệu pilot thật, không môi trường/quyền thật, không liên hệ đối tác. Mọi mục dùng với người thật gắn nhãn `[PREREQ GO OD-M5-02: …]` — nhãn này là điều kiện tiên quyết phải thỏa và được ghi nhận trước khi mục đó được dùng trong một assignment thu evidence thực địa riêng, sau quyết định GO pilot của OD-M5-02.

## 1. Nguồn ràng buộc và cách trace

- **S39-T03** (`docs/sprint-plans/sprint-39.md:23`): soạn bộ mẫu thu evidence (outcome/audit giảm lộ/phản hồi/sự cố, halt protocol); không chạy với người thật, chờ GO OD-M5-02.
- **Yêu cầu roadmap** (`docs/sprint-plans/sprint-39.md:11`): đối tác và người tham gia thật ký phạm vi, quyền, trách nhiệm, thời gian/điều kiện dừng và mở lại; dùng môi trường/dữ liệu/workload được phép; job kỹ thuật không tương tác, người thật chỉ làm nghiệp vụ, vận hành, phản hồi và phê duyệt thật; thu phản hồi người dùng/operator, evidence workflow và giới hạn, sự cố và containment/rollback; thiếu quyền hoặc người tham gia thì vẫn NO-GO, không thay bằng drill lab, vai synthetic hay owner dự án tự chạy test; chỉ đóng khi owner liên quan ký kết quả.
- **Đề xuất chờ duyệt** (`docs/sprint-plans/sprint-39.md:13`): pilot giới hạn theo workload/tổ chức đã chọn, quyền ngắn hạn, bật từng phạm vi có kiểm soát. Không lấy số thời gian, lưu lượng, retention, capacity, SLO/RPO/RTO làm gate khi chưa có điều kiện đo và owner duyệt — bộ mẫu này không đặt gate số nào; mọi tiêu chí đạt/không đạt chỉ được tham chiếu tới tiêu chí owner đã ký trước phiên thu (nơi có), không suy diễn từ lab.
- **OD-M5-01** (`:29`): owner chỉ định đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call và developer độc lập; chốt use case, người tham gia, workload và cách giảm lộ/lưu evidence.
- **OD-M5-02** (`:30`): owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại. Tách quyền rehearsal khỏi quyết định GO pilot; sự cố/quyền mất thì dừng, chỉ mở lại khi người có thẩm quyền chấp thuận.
- **OD-M5-03** (`:31`): các owner xác nhận disposition sự cố, kết quả và giới hạn sau pilot — là đầu ra của T05/dossier pilot, không phải của phiên thu. Đóng phiên thu (§10) không phải disposition OD-M5-03.
- **Dossier T01 §3** (ma trận claim): bốn claim pilot tương ứng F13/F08/F09/F12 và giới hạn giữ nguyên của từng claim. Bộ mẫu này truy được đúng bốn claim đó ở §5–§6 và ghi rõ F12 thuộc kiểm T04, không tự claim qua form T03.
- **Dossier T01 §4–§5**: vai trò/quyền/dữ liệu dự kiến và dự thảo điều kiện dừng/mở lại (chưa có hiệu lực tới khi ký — B-08). Phân vai ở §3 của kit này dùng đúng các vai đó, không tự điền tên.
- **Procedure T02**: phân vai operator/observer/authority (§2), semantics pending/pin và reconcile `UNKNOWN` (§4–§5), checklist kiểm trước mở lại (§6), tiêu chí halt H-1..H-10 (§8), hồ sơ tối thiểu của một lần chạy (§9), ánh xạ BLOCKER (§10). Halt protocol ở §9 của kit này áp H-1..H-10 nguyên vẹn vào phiên thu thực địa, không thêm bỏ tiêu chí halt.
- **Mẫu giảm lộ S38-T02** (`artifacts/sprint-38/workers/S38-T02-A1.md`): credential chỉ qua env, giá trị không bao giờ in/log/lưu, report chỉ chứa fingerprint sha256 rút gọn; env allowlist cho tiến trình con; report/log không chứa secret marker, đường tuyệt đối hay traceback; thiếu credential/runtime thì `BLOCKED`, không thành skip xanh. Template audit ở §6 dùng các nguyên tắc này làm tiền lệ thiết kế — danh mục trường được lưu trong pilot do owner dữ liệu duyệt riêng (B-03), kit không tự áp giá trị lab thay quyết định đó.

## 2. Nguyên tắc chung áp cho mọi form

Các nguyên tắc dưới đây áp cho toàn bộ §3–§11. Form nào thiếu dữ kiện do chưa thỏa nguyên tắc này thì ghi `BLOCKED` hoặc `NOT_COLLECTED` với lý do, không ghi PASS và không bỏ trống lặng im.

- **Chưa GO thì chưa thu:** mọi form ở trạng thái trống tại prep này. Chỉ khi quyết định GO OD-M5-02 riêng cho đúng phạm vi/use case/cửa sổ đã ký mới tồn tại, phiên thu mới được mở theo checklist §4. `[PREREQ GO OD-M5-02: quyết định GO ghi nhận được, trỏ tới đúng phạm vi và cửa sổ của phiên thu]`
- **Không thay thế người thật:** drill lab, vai synthetic, owner dự án tự chạy test hay job kỹ thuật trả lời thay đều không tạo evidence thực địa (`docs/sprint-plans/sprint-39.md:11`). Thiếu người thật có mặt trong cửa sổ là `BLOCKED` tại §4, không phải thiếu sót để bù bằng synthetic.
- **Tự báo cáo ≠ tự xác minh:** người dùng/operator tự ghi phản hồi và outcome nghiệp vụ của mình; observer độc lập đối chiếu lại phần kỹ thuật (trạng thái execution, quyết định, mutation) từ bề mặt đã chốt ở B-10. Hai phía ghi riêng, chênh lệch thì ghi chênh lệch, không sửa phía nào cho khớp phía kia.
- **Tách vai bất biến:** người khởi tạo ≠ người phê duyệt cùng một invoke (mẫu lab T03/T04, dossier T01 §4); operator ≠ observer ≠ authority mở lại (procedure T02 §2). Người mở lại không tự kiểm phần việc của mình.
- **Giảm lộ theo danh mục đã duyệt:** chỉ trường thuộc danh mục owner dữ liệu đã duyệt (B-03) mới được lưu. Mặc định mẫu cấm lưu credential/locator thô/payload nhạy cảm và mọi giá trị thô ngoài danh mục, cho tới khi owner dữ liệu duyệt tường minh từng trường cụ thể. Gặp dữ liệu ngoài danh mục là halt H-7 (§9).
- **Không gate số tự chế:** form ghi thời điểm, số đếm mô tả (ví dụ số execution theo trạng thái) và mô tả định tính. Không ô nào quy đổi thành ngưỡng thời gian/lưu lượng/tỉ lệ lỗi/SLO/RPO/RTO; tiêu chí đạt nghiệp vụ, nếu có, phải là tiêu chí owner đã ký trước phiên thu và được tham chiếu bằng mã văn bản, để trống có chủ đích khi chưa có.
- **Truy vết bằng tham chiếu, không chép giá trị cấm:** các form liên kết nhau bằng mã phiên, mã bản ghi và tham chiếu văn bản đã ký. Không form nào chép credential, locator thô hay payload vào phần liên kết.
- **Thiếu là thiếu:** trường chưa thu được ghi `NOT_COLLECTED` kèm lý do và mục blocker liên quan; bề mặt audit chưa nằm trong phạm vi đã chốt ghi gap B-10. Đóng phiên (§10) liệt kê mọi thiếu này cho T05, không chuyển thiếu thành PASS từng phần.
- **Không tự đóng kết quả:** phiên thu không disposition sự cố, không kết luận claim pilot đạt, không đóng pilot. Disposition thuộc owner theo OD-M5-03 ở T05; vai trò của kit chỉ bảo đảm hồ sơ đủ truy vết để owner disposition được.

## 3. Phân vai: người thật và job kỹ thuật

Bảng này phân định ai làm việc thật, ai chỉ là job kỹ thuật không tương tác, và evidence nào do từng vai tạo. Mọi ô người đều chờ chỉ định theo OD-M5-01/02 (B-02..B-05); kit không tự điền tên. `[PREREQ GO OD-M5-02: vai được cấp quyền cho đúng phạm vi phiên thu đã GO]`

| Vai | Làm việc thật trong phiên thu | Cấm làm | Evidence vai này tạo |
| --- | --- | --- | --- |
| **Người dùng thật** của đối tác | Chạy workflow nghiệp vụ thật trong scope đã ký; tự ghi phản hồi §7A | Thao tác kỹ thuật thay job/runner; nhờ job kỹ thuật nhập liệu/decide thay; phê duyệt invoke do mình khởi tạo | Outcome nghiệp vụ (§5), phản hồi người dùng (§7A) |
| **Người phê duyệt nghiệp vụ thật** | Decide các invoke chờ phê duyệt trong scope; ghi lý do quyết định ở mức trường đã duyệt (§7A) | Tự khởi tạo rồi tự decide cùng invoke; decide thay khi đã hết hạn/sai hình dạng | Quyết định nghiệp vụ đối chiếu ở §5–§6, phản hồi phê duyệt (§7A) |
| **Operator/on-call đại diện** | Vận hành trong phạm vi đã duyệt: dừng tiếp nhận, cô lập, giữ pending khi halt; trực trong cửa sổ; ghi phản hồi operator (§7B) | Tự xác minh kết quả của chính mình thay observer; tự mở lại khi đã chạm điều kiện dừng; mở rộng phạm vi quá văn bản đã ký | Log vận hành của phiên, phản hồi operator (§7B), halt log phía thực thi (§9) |
| **Authority dừng/mở lại** | Chấp thuận mở lại phiên sau halt khi đủ điều kiện §9; ra quyết định giữ dừng | Mở lại thay owner khác ngoài thẩm quyền; mở lại khi checklist mở/đóng phiên còn dòng chưa ký | Quyết định mở lại/giữ dừng ghi tên vai, thời điểm, phạm vi |
| **Observer độc lập / người giữ evidence** | Chỉ đọc: chụp baseline và snapshot đối chiếu; ký đối chiếu audit §6 và checklist §4/§10; nhận bàn giao hồ sơ phiên. Hai vai đọc này có thể do một người chỉ-đọc đảm nhiệm nếu văn bản GO nêu tên như vậy, với hai chữ ký ghi riêng cho đối chiếu và bàn giao | Mọi mutation; decide thay approver; mở lại; trả lời phản hồi thay người dùng/operator | Đối chiếu §5–§6, ký checklist, chỉ mục hồ sơ §11 |
| **Sponsor nghiệp vụ / owner dữ liệu / owner vận hành** | Ký phạm vi, danh mục dữ liệu và giảm lộ, điều kiện dừng/mở lại trước phiên; disposition sau pilot thuộc T05/OD-M5-03 | Thực thi thay operator trong phiên; tự điền kết quả thay người dùng thật | Văn bản phê duyệt được §4 tham chiếu |
| **Job kỹ thuật** (provision/runner/capture/teardown) | Không tương tác: provision/teardown identity, tenant, fixture theo cơ chế đã duyệt; xuất snapshot và bản audit giảm lộ theo danh mục B-03; thu hồi quyền ngắn hạn khi đóng phiên | Nhập liệu nghiệp vụ; decide; trả lời form thay người thật; tự mở lại; tự quyết disposition | Snapshot/bản xuất giảm lộ là đầu vào cho observer ký, không tự là verdict |
| **AI principal** (chỉ khi pilot đã duyệt gồm AI) | Tiêu thụ cùng contract qua governed toolset nếu có trong scope; bị deny/approval như người (mẫu F13 lab) | Vượt grant của phiên; trả lời phản hồi thay người; tự resume sau decision ngoài thiết kế đã duyệt | Bản ghi governed tương ứng đối chiếu ở §5–§6 |
| **Developer độc lập** | Không có vai trong phiên thu T03; kiểm DX/deploy/upgrade là nội dung T04 riêng | Dùng developer độc lập làm người dùng/phê duyệt thật thay thế trong T03 | Ngoài phạm vi kit này |

Nguyên tắc phân vai bất biến:

- Job kỹ thuật không tương tác với người; người thật chỉ làm nghiệp vụ, vận hành, phản hồi và phê duyệt thật (roadmap `docs/sprint-plans/sprint-39.md:11`; dossier T01 §4).
- Đầu ra của job kỹ thuật (snapshot, bản audit giảm lộ) chỉ thành evidence khi observer độc lập đối chiếu và ký; job không tự ký thay observer và observer không tự tạo số liệu thay job.
- Ba vai operator/observer/authority phải có mặt hoặc có kênh liên lạc đã ký trong cửa sổ trước khi phiên mở; thiếu một vai là `BLOCKED` tại §4 (tinh thần procedure T02 §2, H-1/H-9).
- AI principal: có/không dùng AI trong pilot chưa quyết (B-07). Hàng AI chỉ có hiệu lực khi văn bản GO/OD-M5-02 nêu tường minh; nếu AI không thuộc scope thì ghi `N/A` kèm văn bản đó, không để trống.

## 4. Checklist mở phiên thu

Mở phiên thu là cửa vào read-only và signed: chưa thỏa mọi ô dưới đây thì phiên không mở, không thu trước rồi bù hồ sơ sau. Checklist này mở đầu cho một assignment thu evidence thực địa riêng sau GO; việc soạn kit này không thỏa ô nào trong đó. `[PREREQ GO OD-M5-02: toàn bộ O-1..O-12, đặc biệt O-1]`

| # | Điều kiện mở phiên | PREREQ / BLOCKER mở khoá bằng | Bằng chứng ghi nhận trước khi mở |
| --- | --- | --- | --- |
| O-1 | Quyết định GO pilot riêng theo OD-M5-02 đã ký cho đúng use case, workload, phạm vi và cửa sổ của phiên này — tách khỏi quyền rehearsal của T02 | `[PREREQ GO OD-M5-02: văn bản GO ghi nhận được trong repo/plan (B-01/B-02/B-07/B-08)]` | Tham chiếu văn bản GO: phạm vi, cửa sổ, vai được cấp quyền |
| O-2 | Sponsor nghiệp vụ và owner dữ liệu/vận hành đã ký phạm vi nghiệp vụ của phiên và danh mục dữ liệu được dùng | `[PREREQ GO OD-M5-02: chữ ký phạm vi + danh mục dữ liệu (B-01/B-02/B-03)]` | Danh mục trường evidence được lưu; dữ liệu cấm phải loại trước khi lưu |
| O-3 | Người dùng thật và người phê duyệt thật đã chỉ định, đúng tư cách đại diện, có mặt trong cửa sổ | `[PREREQ GO OD-M5-02: chỉ định người thật (B-05)]` | Danh sách vai đã ký; người khởi tạo ≠ người phê duyệt |
| O-4 | Operator/on-call, authority dừng/mở lại và observer độc lập đã chỉ định bằng tên/vai, ba vai tách nhau, có mặt trong cửa sổ | `[PREREQ GO OD-M5-02: chỉ định B-04 cho cả ba vai; observer ≠ operator ≠ authority mở lại]` | Danh sách vai đã ký; cấu hình quyền chỉ đọc của observer |
| O-5 | Pilot profile exact tại môi trường pilot đã lập và admission trên môi trường đó: candidate revision/digest sẽ chạy, closure, graph/schema/contract pin, runtime tại host pilot | `[PREREQ GO OD-M5-02: môi trường + pilot profile (B-06); giá trị lab S38 không mượn thay]` | Manifest profile đã pin; kết quả admission trên môi trường pilot |
| O-6 | Quyền ngắn hạn cho đúng phạm vi phiên đã cấp; credential/secret handling qua kênh owner vận hành đã duyệt; cơ chế job kỹ thuật không tương tác đã chốt | `[PREREQ GO OD-M5-02: ma trận quyền + credential handling (B-07)]` | Tham chiếu phê duyệt quyền; mô tả kênh truyền không lưu giá trị thô |
| O-7 | Điều kiện dừng/mở lại và halt protocol §9 đã ký cho phiên này; không ô ngưỡng số nào bị suy diễn | `[PREREQ GO OD-M5-02: điều kiện dừng/mở lại đã ký (B-08)]` | Bản điều kiện đã ký gắn hồ sơ phiên; xác nhận mọi vai đọc §9 |
| O-8 | Phạm vi audit tối thiểu cho phiên đã chốt đủ để observer ký §6, hoặc gap được ghi tường minh là residual của phiên | `[PREREQ GO OD-M5-02: phạm vi audit tối thiểu (B-10) do owner dữ liệu/vận hành chốt]` | Danh mục bề mặt observer đối chiếu |
| O-9 | Tiêu chí outcome nghiệp vụ (nếu phiên dùng để đánh giá đạt/không đạt) đã ký trước phiên, hoặc phiên ghi tường minh là chỉ thu mô tả, không đánh giá | `[PREREQ GO OD-M5-02: tiêu chí đã ký hoặc tuyên bố không đánh giá (B-01/B-02)]` | Mã văn bản tiêu chí, hoặc dòng tuyên bố không đánh giá |
| O-10 | Tiền đề claim được dùng trong phiên đã truy được trạng thái duyệt; B-09 (tiền đề S38/M4) đã disposition — M4 đóng theo OD-M4-05, gồm duyệt GAP OD-M4-04 cho S38 — là tiền đề mở phiên bắt buộc kể cả khi phiên không claim ô M4 nào; các ô chưa duyệt khác (kể cả X-01, traverse, F09 mọi cửa) không được claim | `[PREREQ GO OD-M5-02: B-09 đã disposition (M4 đóng theo OD-M4-05) trước khi mở phiên, không có lựa chọn không-claim cho B-09; disposition B-10/B-11/B-12 cho đúng ô phiên dùng, hoặc phiên không claim các ô đó]` | Bảng ô claim ↔ trạng thái duyệt gắn hồ sơ phiên; ghi nhận quyết định đóng M4 theo OD-M4-05 truy được trong repo/plan |
| O-11 | Điểm/phạm vi thu của phiên đã chọn: đúng một use case/workload unit trong scope GO; nêu rõ cái gì **ngoài** điểm thu bị cấm chạm | `[PREREQ GO OD-M5-02: điểm chọn thuộc scope GO (B-01)]` | Mô tả điểm thu, biên phạm vi, mốc thời gian mở dự kiến |
| O-12 | Baseline trước mở: observer chụp baseline điểm thu (danh sách execution/pending hiện có ở dạng đã giảm lộ) và xác nhận job kỹ thuật sẵn sàng xuất snapshot | `[PREREQ GO OD-M5-02: baseline chụp trong cửa sổ đã GO, trước workflow thật đầu tiên của phiên]` | Tham chiếu snapshot baseline; chữ ký observer |

Ghi chú mở phiên:

- Thiếu một ô O là `BLOCKED` với mã B tương ứng; không "mở thử một phần". Hành động nghiệp vụ xảy ra trước khi phiên mở không được điền ngược thành evidence của phiên.
- Profile đổi sau mở phiên thì mất hiệu lực cho ô chịu tác động: dừng phần đó, re-pin và chạy bù đúng ô đã chịu tác động trên môi trường đã duyệt trước khi thu tiếp (nguyên tắc OD-M4-04, dossier T01 §2; halt H-6 ở §9).
- Cửa sổ hết hạn giữa phiên là halt H-1/H-9, không tự gia hạn.

## 5. Form outcome nghiệp vụ

Một bản ghi cho mỗi workflow execution thuộc điểm thu trong cửa sổ phiên. Form tách bạch hai kết quả hay bị trộn: kết quả kỹ thuật của execution và kết quả nghiệp vụ do người thật xác nhận. `[PREREQ GO OD-M5-02: execution thuộc điểm thu đã GO (O-1/O-11) và do người thật trong scope khởi tạo/phê duyệt]`

### 5A. Bản ghi từng execution

| Trường | Cách ghi | Nguồn/đối chiếu |
| --- | --- | --- |
| Mã phiên thu / mã bản ghi | Mã do §4 cấp và số thứ tự trong phiên; không chứa dữ liệu nghiệp vụ thô | §4, §11 |
| Thời điểm bắt đầu / kết thúc (mô tả) | Mốc thời gian trong cửa sổ phiên; chỉ mô tả, không đối chiếu ngưỡng | Đồng hồ phiên đã chốt ở O-11 |
| Vai khởi tạo / vai phê duyệt | Vai đã chỉ định (§3); hai vai phải khác nhau khi có decide | O-3; dossier T01 §4 |
| Bước nghiệp vụ trong scope | Tham chiếu bước/use case thuộc văn bản GO, không chép payload | O-1/O-11 |
| Tham chiếu execution đã giảm lộ | Dạng tham chiếu/`request_key` chỉ khi thuộc danh mục B-03; ngoài danh mục ghi `NOT_STORED_BY_CATALOGUE` | B-03; §6 |
| Contract / definition và pin | Tham chiếu pilot profile đã pin ở O-5 | O-5 |
| Trạng thái kỹ thuật quan sát | Một trong: `PENDING` / `COMMITTED` / `DENIED` / `UNKNOWN` / `BLOCKED` / `HALTED`, kèm thời điểm quan sát | Observer đối chiếu §6 (procedure T02 §4–§5) |
| Kết quả nghiệp vụ (người thật xác nhận) | Một trong: đạt mục đích nghiệp vụ / không đạt / một phần / chưa xác định — kèm mô tả ngắn bằng lời của người dùng/approver, chỉ trong trường đã duyệt | Người dùng/approver tự ghi; tham chiếu tiêu chí O-9 nếu có |
| Đối chiếu kỳ vọng | Khớp tiêu chí đã ký (kèm mã tiêu chí) / lệch kỳ vọng / không đánh giá vì O-9 tuyên bố chỉ thu mô tả | O-9; sponsor nghiệp vụ |
| Số quyết định quan sát | Số quyết định gắn execution này theo observer (mô tả); kỳ vọng một quyết định hợp lệ cho mỗi committed | §6; dossier T01 §4 |
| Liên kết | Mã bản ghi audit (§6), mã phản hồi (§7), mã sự cố (§8), halt log (§9) — mục nào không có ghi `NONE` | §6–§9 |
| Giới hạn/gap của bản ghi | Thiếu trường nào, bề mặt nào chưa đối chiếu được, lý do | B-10; `NOT_COLLECTED` khi thiếu |

### 5B. Tổng hợp outcome của phiên (đóng phiên)

- Đếm mô tả theo trạng thái kỹ thuật và theo kết quả nghiệp vụ của 5A; liệt kê mọi khoảng trống số thứ tự bản ghi và giải thích từng khoảng trống (bản ghi bị halt, ngoài scope, chưa thu được).
- Người dùng/approver và sponsor (nếu có mặt theo O-2/O-9) ghi nhận tóm tắt nghiệp vụ bằng lời: mục đích đạt tới đâu, cái gì ngoài kỳ vọng, cái gì phiên thu không bao phủ được. Tóm tắt này là tự báo cáo (§7), không phải verdict kỹ thuật.
- Observer ghi phần không đối chiếu được; operator ghi phần vận hành chưa xong. Ba phần ghi riêng, không gộp thành một giọng văn chung.

### 5C. Truy vết claim pilot trong tổng hợp

Tổng hợp của phiên chỉ **tham chiếu** claim, không verdict claim. Disposition thuộc T05/OD-M5-03.

| Claim pilot (dossier T01 §3) | Bản ghi của phiên tham chiếu tới | Giới hạn giữ nguyên không được form này xoá |
| --- | --- | --- |
| F13 — cùng contract cho app/automation/AI và người thật | 5A có đủ chuỗi khởi tạo → phê duyệt thật → trạng thái kỹ thuật | Lab không thay người thật; traverse chỉ claim khi B-12 đã mở và journey dùng traverse |
| F08 — governance có hiệu lực sống trên môi trường pilot | 5A trạng thái `DENIED` và audit §6 khi có deny/revoke thật trong scope | X-01 giữ `NOT_CHECKED` cho tới khi B-11 mở; contract §6.4 waive phải ghi tường minh, không suy diễn |
| F09 — evidence đủ để owner đối chiếu sau pilot | Chỉ mục hồ sơ §11 + audit §6 đã giảm lộ | F09 lab là partial: audit mọi cửa, correlation đầy đủ, retention/tamper chỉ claim khi B-10 chốt và có evidence riêng trên pilot profile |
| F12 — sửa nghiệp vụ một lần, công bố an toàn | Ngoài phạm vi form T03; chỉ ghi nhận nếu profile đổi giữa phiên thì halt H-6 | Kiểm F12 thuộc T04; nếu pilot đóng băng phiên bản thì ghi F12 ngoài claim pilot (dossier T01 §3) |

## 6. Template audit đã giảm lộ

Template này tạo bản audit của phiên theo mẫu báo cáo giảm lộ của S38-T02 và phạm vi audit tối thiểu đã chốt ở O-8/B-10. Job kỹ thuật xuất bản giảm lộ; observer độc lập đối chiếu và ký. `[PREREQ GO OD-M5-02: danh mục trường được lưu (B-03) và phạm vi audit (B-10) đã chốt ở O-2/O-8]`

### 6A. Đầu gói audit của phiên

| Trường | Cách ghi |
| --- | --- |
| Mã phiên thu / cửa sổ quan sát | Tham chiếu §4; mốc mở phiên và mốc đóng/halt |
| Pilot profile pin | Tham chiếu manifest O-5 (revision/digest/contract pin) |
| Danh mục trường được lưu | Tham chiếu văn bản B-03; bản audit chỉ chứa các trường này |
| Bề mặt included / excluded | Bề mặt observer đối chiếu được liệt kê tường minh; bề mặt ngoài phạm vi ghi gap B-10, không ký thay |
| Observer ký nhận | Vai observer độc lập (§3), thời điểm đối chiếu |

### 6B. Dòng audit từng sự kiện quan sát

| Trường | Cách ghi |
| --- | --- |
| Số thứ tự dòng / thời điểm | Thứ tự trong phiên; mốc thời gian mô tả |
| Cửa thao tác | read / resolve / invoke / decide / deny / replay / reconcile / provision / teardown — chỉ ghi cửa thuộc phạm vi B-10 đã chốt; cửa chưa có audit ghi `NOT_IN_SCOPE` kèm gap, không suy ra từ ledger lab |
| Vai thực hiện | Vai §3 của actor; không ghi credential |
| Tenant/biên phạm vi (đã giảm lộ) | Chỉ khi thuộc danh mục B-03; ngoài ra ghi `NOT_STORED_BY_CATALOGUE` |
| Tham chiếu execution (đã giảm lộ) | Cùng quy tắc lưu như §5A; đủ để nối dòng audit với bản ghi outcome |
| Revision/contract pin | Tham chiếu O-5 |
| Kết quả quan sát | `COMMITTED` / `DENIED` / `PENDING` / `UNKNOWN` / `BLOCKED` + có/không mutation quan sát được |
| Quyết định gắn kèm | Số quyết định (mô tả) hoặc `NONE`; deny không tạo quyết định được ghi là quan sát, không suy diễn thành claim audit mọi cửa |
| Correlation actor–tenant–revision–outcome | `có` khi đủ ở mức B-10 đã chốt; thiếu thì ghi gap B-10 cho dòng đó |
| Tham chiếu snapshot trước/sau | Mã snapshot của job kỹ thuật đã xuất; observer đối chiếu equality quanh deny/replay/reconcile |
| Fingerprint (nếu cần nhận diện chủ thể) | Chỉ fingerprint rút gọn theo phương pháp owner đã duyệt; giá trị credential thô không bao giờ vào bản audit |

### 6C. Kiểm giảm lộ trước khi lưu (observer ký từng dòng)

| # | Hạng mục kiểm | Kết quả chặn đóng phiên khi |
| --- | --- | --- |
| R-1 | Không credential/locator thô/payload nhạy cảm ngoài danh mục B-03 trong gói audit | Phát hiện giá trị thô |
| R-2 | Không secret marker, đường tuyệt đối, traceback hay giá trị môi trường ngoài allowlist trong bản xuất (mẫu quét của S38-T02) | Phát hiện marker/path/traceback |
| R-3 | Mọi trường có mặt đều thuộc danh mục O-2; trường ngoài danh mục đã loại trước khi lưu và việc loại được ghi | Trường ngoài danh mục còn trong gói |
| R-4 | Fingerprint, nếu có, ở dạng rút gọn đã duyệt; không suy ra được giá trị gốc trong gói | Giá trị gốc khôi phục được từ gói |
| R-5 | Dòng audit nối được với bản ghi outcome §5 bằng tham chiếu đã giảm lộ; dòng mồ côi được giải thích | Dòng mồ côi không giải thích |
| R-6 | Gap B-10 (bề mặt chưa audit, X-01 chưa kiểm, traverse chưa chạy nếu liên quan) được liệt kê tường minh, không ký PASS thay | Gap bị che giấu bằng PASS |

Ký nhận: observer xác nhận gói audit khớp danh mục B-03 và phạm vi B-10; operator không ký thay phần audit của việc mình thực thi. Tamper-evidence, retention và export chỉ được ghi là đã có khi B-10/B-03 chốt cơ chế tương ứng và phiên thu thực sự dùng nó; mặc định ghi `NOT_ESTABLISHED_IN_SCOPE` kèm gap, đúng giới hạn F09 partial của dossier T01 §3.

## 7. Form phản hồi người dùng / operator

Hai form riêng cho hai vai; vai nào không trả lời thì ghi `NOT_COLLECTED` kèm lý do tại đóng phiên, không để vai khác trả lời thay. Phản hồi là tự báo cáo: nó được đối chiếu với §5–§6 khi cần, nhưng không tự thay đối chiếu đó. `[PREREQ GO OD-M5-02: người trả lời là người thật đã chỉ định trong cửa sổ GO (O-3/O-4)]`

### 7A. Phản hồi người dùng / người phê duyệt

| Trường | Cách ghi |
| --- | --- |
| Mã phiên / mã bản ghi outcome liên quan | Tham chiếu §5A |
| Vai người trả lời | Người dùng thật / người phê duyệt thật (§3) |
| Việc vừa làm | Bước nghiệp vụ trong scope bằng lời người làm; không chép payload ngoài danh mục |
| Kết quả mong đợi | Theo tiêu chí O-9 nếu có; chưa có thì ghi mong đợi nghiệp vụ tự mô tả, không quy thành tiêu chí đo |
| Kết quả quan sát được | Người dùng/approver tự mô tả; tách kết quả nghiệp vụ khỏi trạng thái kỹ thuật |
| Điểm nghẽn | Khó hiểu ở tài liệu/hướng dẫn, phải hỏi trợ giúp, chờ đợi, hiểu nhầm — mô tả cụ thể khiến người khác làm được việc |
| Mức độ tự mô tả | Một trong: chặn việc / gây chậm hoặc nhầm / chỉ là nhận xét — kèm đoạn mô tả; mức này là lời người trả lời, không phải thang gate của kit |
| Đề xuất thay đổi | Ghi nguyên văn đề xuất; disposition thuộc owner sau pilot, không tự áp trong phiên |

### 7B. Phản hồi operator

| Trường | Cách ghi |
| --- | --- |
| Mã phiên / khoảng thời gian trực | Tham chiếu §4 và cửa sổ đã ký |
| Vai / phiên trực | Operator/on-call đại diện (§3) |
| Tình huống vận hành quan sát được | Diễn tiến vận hành nhìn thấy được; liên kết mã sự cố §8 nếu có |
| Hành động đã thực hiện trong thẩm quyền | Chỉ thao tác thuộc văn bản đã ký (dừng tiếp nhận, cô lập, giữ pending…); thao tác ngoài thẩm quyền phải là `NONE` kèm ghi nhận sự cố |
| Điều kiện dừng đã chạm | Mã H của §9 nếu có, hoặc `NONE` |
| Việc chưa xử lý được / cần owner | Liệt kê mở cho đóng phiên §10 và T05; không tự disposition |

## 8. Log sự cố và phân loại

Một dòng cho mỗi sự cố quan sát trong cửa sổ phiên, kể cả sự cố do người dùng phát hiện qua phản hồi §7. Không sự cố nào được xoá khỏi log khi đã ghi; disposition chỉ thêm trường, không viết lại mô tả gốc. `[PREREQ GO OD-M5-02: sự cố phát sinh trong phiên đã GO; log do operator/observer ghi tại chỗ, không dựng lại sau phiên]`

| Trường | Cách ghi |
| --- | --- |
| Mã sự cố / thời điểm phát hiện | Số thứ tự trong phiên; mốc phát hiện và mốc ghi log |
| Vai phát hiện / vai ghi | Vai §3; người phát hiện được ghi nhận, không tự gán vai khác |
| Mã phiên / điểm thu / profile pin | Tham chiếu §4/O-5 |
| Mô tả ngắn đã giảm lộ | Chỉ trường B-03; không payload/credential/locator thô |
| Tham chiếu liên quan | Bản ghi outcome (§5), dòng audit (§6), `request_key`/execution đã giảm lộ nếu được lưu, mã `UNKNOWN` nếu liên quan |
| Phân loại | Một mã I-1..I-10 dưới đây; phân loại lại sau này ghi thêm dòng phân loại mới, giữ mã cũ |
| Trạng thái ngay lúc phát hiện | Tiếp tục trong scope / halt theo §9 / phiên đóng — kèm mã H nếu halt |
| Bằng chứng bảo toàn | Mã snapshot/audit/phản hồi đã lưu để đối chiếu |
| Hành động containment đã làm | Actor và thao tác trong thẩm quyền đã ký (dừng tiếp nhận, cô lập, giữ pending/pin — procedure T02 §4–§5); `NONE` nếu chưa làm kèm lý do |
| Disposition của owner | Vai owner có thẩm quyền, quyết định, thời điểm; trống cho tới khi owner disposition — log không tự đóng |
| Trạng thái log | `MỞ` / `TREO-CHƯA-DISPOSITION` / `ĐÃ-DISPOSITION` (disposition nhưng còn residual cho T05 phải ghi residual) |

Phân loại sự cố:

| Mã | Lớp sự cố | Halt liên quan (§9) |
| --- | --- | --- |
| I-1 | Quyền/identity: mất/thu hồi quyền, grant hết hiệu lực, identity không khớp vai đã ký, cửa sổ hết | H-1, H-2 |
| I-2 | Ranh giới phạm vi/tenant: rò rỉ xuyên phạm vi, ghi lọt qua cô lập, tác động ngoài điểm thu | H-4, H-7 |
| I-3 | Toàn vẹn execution: double-commit, mutation nửa vời, mất pending, pin trôi/đổi không truy được | H-3, H-4, H-6 |
| I-4 | Kết quả chưa rõ: `UNKNOWN` reconcile treo, replay không nhất quán | H-5 |
| I-5 | Audit/observer: không đối chiếu được state/audit, snapshot mâu thuẫn, thiếu bề mặt trong B-10 | H-3, H-10 |
| I-6 | Lộ dữ liệu/evidence: dữ liệu ngoài danh mục B-03, giá trị thô xuất hiện trong hồ sơ | H-7 |
| I-7 | Profile trôi: candidate/app/policy/graph/layout lệch pin chưa re-pin/chạy bù | H-6 |
| I-8 | Vận hành/phiên: thiếu vai có mặt, mất liên lạc authority, không còn người trực có thẩm quyền | H-1, H-9 |
| I-9 | Nghiệp vụ/người dùng: outcome không đạt kỳ vọng, phản hồi ở mức chặn việc, quy trình mơ hồ gây hiểu nhầm | — (ghi log và liên kết §7; halt chỉ khi chạm H tương ứng) |
| I-10 | Khác: mô tả tự do, để owner phân loại lại sau pilot | Theo disposition owner |

Nếu phiên kết thúc mà không sự cố nào được ghi, observer và operator cùng ký dòng "không sự cố quan sát trong phiên" kèm cửa sổ đã bao phủ. Dòng này chỉ nói về quan sát trong phiên, không suy ra "không có rủi ro".

## 9. Halt protocol khi chạm điều kiện dừng

Halt của phiên thu dùng nguyên tiêu chí H-1..H-10 của procedure T02 §8. Chạm một tiêu chí là halt, không cần "đủ nặng" và không cần chờ đủ nhiều tiêu chí. `[PREREQ GO OD-M5-02: điều kiện dừng/mở lại đã ký ở O-7/B-08; authority và liên lạc trong cửa sổ đã chốt ở O-4]`

Quy trình halt, theo thứ tự:

1. **Bất kỳ vai nào cũng halt được:** operator, observer, authority (procedure T02 §8). Người dùng/người phê duyệt thật dừng hành động nghiệp vụ của mình và báo cáo ngay cho operator/observer; việc họ dừng không tự mở lại phiên.
2. **Dừng mutation và tiếp nhận mới trong phạm vi bị ảnh hưởng:** giữ tiếp nhận đang dừng trong phạm vi đó, giữ nguyên pending và pin, không retry/decide/chạy lại nghiệp vụ tự ý, không tự cấp lại quyền tại chỗ, không restore lần hai tự ý (procedure T02 §4–§5, §8).
3. **Bảo toàn bằng chứng:** snapshot/audit/phản hồi đã thu được giữ nguyên dạng đã giảm lộ; ghi halt log gồm thời điểm, mã H, vai halt, phạm vi, mã sự cố §8 liên quan, mốc snapshot bảo toàn.
4. **Thông báo authority và owners** qua kênh đã ký trước mọi thao tác tiếp theo trong phạm vi bị ảnh hưởng.
5. **Reconcile `UNKNOWN`** chỉ qua cơ chế đã duyệt (procedure T02 bước 4): record theo `request_key` ở session mới khi thuộc danh mục, hoặc giữ treo có hồ sơ chặn mở lại — không suy đoán "chắc đã/chưa commit". Ghi hồ sơ treo/disposition residual chỉ bảo toàn hồ sơ, không thay thế reconcile có kết quả và không gỡ chặn mở lại phần liên quan.
6. **Mở lại phiên thu** chỉ khi: nguyên nhân đã disposition bởi owner có thẩm quyền; kiểm lại toàn bộ checklist §4 (đặc biệt ô gây halt) và các dòng liên quan của checklist đóng phiên §10 đã thỏa và không còn `UNKNOWN` chưa reconcile xong ở phần định mở lại (ghi treo/disposition residual không gỡ chặn này); dữ liệu/audit đối chiếu được ở phạm vi đã chốt; authority chấp thuận mở lại tường minh bằng tên vai; cửa sổ/quyền còn hiệu lực hoặc đã được làm mới; profile đã re-pin và chạy bù ô chịu tác động nếu có trôi. Không ai tự mở lại.
7. **Đánh dấu đoạn phiên:** bản ghi thu được trước halt giữ nguyên kèm mốc `HALTED`; phần thu sau mở lại có mốc mở lại riêng, không viết lại hay gộp ngược bản ghi trước halt. Phiên bị halt một phần không được trình bày là phiên PASS.
8. Phân biệt `BLOCKED` (chưa thỏa §4 nên phiên chưa mở) với `HALTED` (đã mở rồi chạm điều kiện dừng): hai trạng thái ghi khác nhau, không dùng `BLOCKED` để che sự cố đã xảy ra trong phiên.

Bảng halt áp vào phiên thu:

| # | Tiêu chí halt (procedure T02 §8) | Áp dụng trong phiên thu thực địa | Hành động ngay |
| --- | --- | --- | --- |
| H-1 | Thiếu/rớt một ô mở phiên, vai vắng mặt, cửa sổ hết hạn | Ô O nào rớt giữa phiên hoặc cửa sổ hết trước khi đóng | Không thu tiếp; ghi mã O/B tương ứng; giữ dừng tới entry lại §4 |
| H-2 | Quyền bị mất/thu hồi, grant hết hiệu lực, identity không khớp vai đã ký | Người tham gia/operator/observer mất quyền sống trong scope | Dừng thu trong phạm vi liên quan; không cấp lại quyền tại chỗ ngoài cơ chế đã ký |
| H-3 | Observer không đối chiếu được state/audit | Snapshot mâu thuẫn, không đọc được bề mặt B-10 đã chốt | Bảo toàn hiện trạng; ghi chênh lệch; không suy đoán để thu tiếp |
| H-4 | Double-commit, mutation nửa vời, rò rỉ xuyên tenant/phạm vi, ghi lọt qua cô lập | Quan sát trên workflow thật của phiên | Đóng băng phạm vi liên quan; ghi sự cố I-2/I-3; thông báo authority + owners |
| H-5 | `UNKNOWN` chưa reconcile được — kể cả đã ghi treo đủ dữ kiện — hoặc không ghi treo đủ dữ kiện | Execution thật trong phiên nhận kết quả chưa rõ | Giữ treo; chặn mở lại phần liên quan; ghi hồ sơ/disposition residual không thay thế reconcile có kết quả; chỉ reconcile qua bước 5 của quy trình trên |
| H-6 | Profile trôi khỏi pin đã ký mà chưa re-pin/chạy bù | Candidate/app/policy/graph/layout đổi giữa phiên | Dừng mutation và thu trên ô chịu tác động |
| H-7 | Gặp dữ liệu ngoài danh mục đã duyệt hoặc workload ngoài điểm thu | Trường/dữ liệu ngoài B-03 xuất hiện trong form hoặc workflow | Dừng chạm vào dữ liệu đó; thông báo owner dữ liệu; ghi I-6 |
| H-8 | Rollback point thiếu/sai digest, snapshot sau restore không khớp baseline | Chỉ khi phiên gồm đường restore đã duyệt riêng | Không restore lần hai tự ý; giữ hiện trạng để disposition |
| H-9 | Mất liên lạc với authority hoặc không còn người trực có thẩm quyền | Authority không liên lạc được trong cửa sổ | Giữ dừng; không thu tiếp, không mở lại |
| H-10 | Bất đồng vai về trạng thái hiện tại không giải quyết bằng snapshot observer | Operator/observer/authority bất đồng về kết quả thật đã quan sát | Snapshot observer là mốc sự thật cho phiên; bất đồng còn lại ghi hồ sơ và giữ dừng phần liên quan |

## 10. Checklist đóng phiên thu

Đóng phiên là niêm phong hồ sơ và bàn giao cho T05, không phải disposition kết quả hay sự cố. `[PREREQ GO OD-M5-02: checklist ký trong/phần cuối cửa sổ đã GO; tham chiếu quyết định mở lại của authority nếu phiên từng halt]`

| # | Hạng mục đóng | Cách kiểm tối thiểu | Chặn đóng khi |
| --- | --- | --- | --- |
| CL-1 | Mốc đóng phiên và dừng tiếp nhận của điểm thu được ghi | Marker đóng; không workflow thật mới nào được tiếp nhận sau marker ngoài scope đã đóng | Thiếu marker hoặc còn tiếp nhận không giải thích |
| CL-2 | Chuỗi số thứ tự bản ghi outcome liền mạch | Mọi khoảng trống trong dãy §5A được giải thích (halt, ngoài scope, chưa thu) | Khoảng trống không giải thích |
| CL-3 | Mọi `UNKNOWN` đã reconcile có kết quả, hoặc còn treo được ghi rõ là chặn mở lại phần liên quan | Đối chiếu §5A/§8: committed / không-stored-đã-retry đúng một lần (reconcile có kết quả) / treo có hồ sơ kèm đánh dấu chặn mở lại và hướng disposition tiếp theo — treo không tính là đã xử lý xong để mở lại | `UNKNOWN` lặng im không disposition, treo không ghi rõ chặn mở lại, hoặc treo bị trình bày như đã disposition xong cho phép mở lại |
| CL-4 | Pending và pin được lập danh sách cuối phiên | Danh sách pending còn lại kèm pin; thay đổi so baseline truy được tới actor/bước đã ký | Pending mất/đổi pin không truy được |
| CL-5 | Đối chiếu observer cho §5–§6 đã ký từng phần áp dụng | Dòng chưa kiểm để `NOT_COLLECTED`/gap kèm lý do, không ký thay bằng lời operator | Thiếu ký mà không ghi gap |
| CL-6 | Gói audit giảm lộ qua kiểm R-1..R-6 | Kết quả §6C của observer | Còn giá trị thô hoặc gap bị che |
| CL-7 | Phản hồi user/approver/operator đã thu hoặc ghi `NOT_COLLECTED` theo vai | Đối chiếu danh sách vai O-3/O-4 với §7 | Vai có mặt mà không có phản hồi lẫn lý do |
| CL-8 | Log sự cố đã rà soát: mọi dòng `MỞ`/`TREO` có owner disposition tiếp theo được nêu | Đối chiếu §8 với §5–§7 | Sự cố mở không owner/phương hướng |
| CL-9 | Halt log và quyết định mở lại/giữ dừng (nếu có) đầy đủ | Đối chiếu §9; phiên `HALTED` không được đóng như PASS | Halt thiếu log hoặc mở lại thiếu authority |
| CL-10 | Profile cuối phiên khớp pin O-5 hoặc trôi pin đã disposition | Đối chiếu manifest cuối với O-5 | Trôi pin chưa disposition |
| CL-11 | Quyền ngắn hạn và job kỹ thuật được kết thúc theo cơ chế đã duyệt | Xác nhận thu hồi/hết hiệu lực quyền phiên; teardown job kỹ thuật | Quyền phiên còn sống ngoài cửa sổ không giải thích |
| CL-12 | Xử lý dữ liệu/evidence theo danh mục B-03 (lưu/retention/export/xóa) ở trạng thái tham chiếu được | Tham chiếu quyết định owner; kit không tự xoá ngoài danh mục | Chưa xác định được xử lý theo danh mục |
| CL-13 | Chỉ mục hồ sơ §11 đầy đủ; thiếu mục nào ghi `BLOCKED` cho phần đó | Đối chiếu chỉ mục với thực tế gói hồ sơ | Mục thiếu bị trình bày là đủ |
| CL-14 | Tuyên bố giới hạn ký kèm: phạm vi/cửa sổ/profile/vai thực tế đã bao phủ và các claim chưa disposition | Các vai operator, observer và — khi còn sự cố mở hoặc phiên từng halt — authority cùng ký tuyên bố này | Thiếu tuyên bố giới hạn |

Ký đóng phiên: operator ký phần vận hành, observer ký phần đối chiếu, người giữ evidence ký nhận bàn giao. Sự cố còn mở tại đóng phiên vẫn là sự cố mở trong hồ sơ bàn giao; đóng phiên không tự đóng sự cố.

## 11. Chỉ mục hồ sơ tối thiểu của một phiên thu

Hồ sơ phiên phải chứa tối thiểu các mục sau, mỗi mục ở dạng đã giảm lộ theo B-03. Thiếu mục nào thì phần tương ứng của hồ sơ là `BLOCKED` cho T05, không phải PASS một phần (tinh thần procedure T02 §9). `[PREREQ GO OD-M5-02: chỉ mục lập cho phiên đã GO theo §4]`

- Tham chiếu quyết định GO và checklist mở phiên đã ký (§4)
- Manifest pilot profile exact và admission trên môi trường pilot (O-5)
- Danh sách vai đã chỉ định và danh mục trường được lưu (O-2..O-4)
- Baseline trước phiên và snapshot observer theo mốc (O-12)
- Bản ghi outcome 5A và tổng hợp 5B kèm đối chiếu §5C
- Gói audit giảm lộ §6 kèm kết quả kiểm R-1..R-6
- Form phản hồi §7A/§7B hoặc `NOT_COLLECTED` theo vai
- Log sự cố §8 và halt log/quyết định mở lại §9 (nếu có)
- Checklist đóng phiên §10 đã ký và tuyên bố giới hạn CL-14
- Xác nhận kết thúc quyền/job kỹ thuật và xử lý dữ liệu theo B-03 (CL-11/CL-12)

## 12. Ánh xạ BLOCKER của dossier T01 vào các mục của kit

Trạng thái tại prep này: mọi BLOCKER dưới đây vẫn mở trong nguồn đã đọc — bảng này chỉ nói mục nào của kit bị chặn cho tới khi mở khoá. `[PREREQ GO OD-M5-02: mở khoá từng BLOCKER bằng quyết định của owner tương ứng, không bằng chính kit này]`

| BLOCKER | Mục kit bị chặn |
| --- | --- |
| B-01 đối tác/use case/workload chưa chỉ định | §4 (O-1/O-11), §5 điểm thu |
| B-02 sponsor nghiệp vụ chưa chỉ định/ký phạm vi | §4 (O-1/O-2/O-9), §5B kỳ vọng nghiệp vụ |
| B-03 owner dữ liệu, danh mục dữ liệu/giảm lộ/retention chưa chốt | §2, §5A trường lưu, §6 toàn bộ, §10 CL-12 |
| B-04 operator/on-call và authority chưa chỉ định | §3, §4 (O-4), §9 mở lại, §10 ký đóng |
| B-05 người tham gia thật chưa có/tư cách chưa xác lập | §3, §4 (O-3), §5, §7 |
| B-06 môi trường/pilot profile chưa phê duyệt | §4 (O-5), §5/§6 pin tham chiếu |
| B-07 quyền chưa cấp; tách rehearsal khỏi GO | §3 job kỹ thuật, §4 (O-1/O-6) |
| B-08 điều kiện dừng/mở lại và cửa sổ chưa ký | §4 (O-7), §9 toàn bộ, §10 CL-9 |
| B-09 tiền đề S38/M4 chưa truy được đã duyệt | §4 (O-10, tiền đề mở phiên), §5C mọi claim |
| B-10 phạm vi audit pilot chưa chốt | §6, §4 (O-8), §10 CL-5/CL-6 |
| B-11 X-01 KO-ACL chưa kiểm trên môi trường pilot | §5C claim F08; mọi diễn đạt ACL trong §6 |
| B-12 traverse chưa chạy trên candidate đã pin | §5C claim F13 khi journey dùng traversal |

## 13. Ranh giới không làm trong prep này và bước tiếp theo

- Không chạy thu evidence với người thật, không tạo dữ liệu pilot thật, không bật môi trường/quyền thật, không liên hệ đối tác/người tham gia.
- Không làm S39-T04 (kiểm trải nghiệm developer ngoài nhóm), không lập S39-T05 dossier và không disposition kết quả/sự cố thay owner theo OD-M5-03.
- Không tự quyết OD-M5-01/02, không tự điền tên người/tổ chức vào ô BLOCKER, không đặt gate số, không nâng F09 partial thành đầy đủ, không suy diễn PASS cho X-01 hay traverse, không claim F12 qua form T03.
- Bước tiếp theo thuộc assignment riêng: khi GO OD-M5-02 được cấp cho một phạm vi/workload/cửa sổ cụ thể, một phiên thu thực địa dùng kit này kèm hồ sơ §11 mới được xét. Evidence của phiên đó là đầu vào cho T04 (đối chiếu DX trong phạm vi riêng) và T05 (dossier + OD-M5-03), không tự là quyết định đóng pilot.

## 14. Kiểm chứng của prep

- Kit đối chiếu trực tiếp với sprint-39 T03/roadmap/OD-M5-01..03, dossier T01 §3–§7 + B-01..B-12 và procedure T02 §2–§10 tại base `27bd809`; không chạy live, không vector, không fixture/quyền thật nào.
- Kiểm bao phủ bằng lệnh đếm trên chính file này được ghi trong record `S39-T03-A1.md` (số nhãn PREREQ GO, checklist O/CL, mã H, mã I, mã BLOCKER và claim F).
- Giới hạn: "chưa chỉ định/chưa ký" là kết luận theo nguồn trong repo tại base (như dossier T01 §8); quyết định ngoài repo phải được ghi vào repo/plan mới truy được trước khi mở khoá BLOCKER tương ứng.
