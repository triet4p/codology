# Tư vấn tám quyết định owner M4–M6

`task_id: OD-ADV-01` · `attempt_id: OD-ADV-01-A1` · `consultation_id: OD-ADV-01-C1`
Ngày: 2026-12-12. Nguồn số liệu ban đầu: scout_pack của Main (HEAD `b9e844a`); điều kiện và giới hạn đối chiếu trực tiếp với plan, dossier, review và decision memory. S38-ADV1 đối chiếu qua các record T08/T09 dẫn chiếu F1/F2, không qua bản tư vấn gốc.

**Khuyến nghị tổng thể:** Chốt M4 trước cho đúng lát cắt tích hợp phi production đã được chứng minh. Song song, chuẩn bị một pilot hẹp có đối tác thật và một phương án release hẹp. Tách quyền diễn tập, quyền mở pilot, chữ ký kết quả pilot và quyền phát hành. Theo hồ sơ hiện có, M4 vẫn **MỞ**, M5 có **0 evidence thực địa ở cả chín chiều**, và M6 chưa đủ tiền đề để ký release. Đây là trạng thái hồ sơ, không phải kết luận về những quyết định ngoài repo chưa được ghi nhận.

## 1. OD-M4-05 — Đóng M4 cho đúng profile tích hợp

**Evidence.** S38 hoàn tất 9/9 task, nhưng T08 (`0e4315a`) xác nhận OD-M4-04 cũ chỉ duyệt bump launcher, không duyệt profile, candidate/pair, vector và observable của S38. T09 (`f46256a`) bổ sung đúng hai bằng chứng mà deep-review D3 còn thiếu: wheel pin được cài và chạy ngoài checkout; tiến trình A tạo pending rồi thoát, B mở phiên mới, replay cùng execution và commit đúng một lần theo observer độc lập. Điều đó không biến các lane T03–T06 thành lượt chạy ngoài checkout qua hai tiến trình, cũng không chứng minh reboot hoặc cách ly OS. X-01 vẫn `NOT_CHECKED`; journey không khai Link nên chưa chạy traverse; F09 chỉ có ledger/decision/outbox quan sát được, chưa đủ audit mọi cửa. [S38 plan:7,11,33–34](docs/sprint-plans/sprint-38.md#L7) · [T07 dossier:161–174](artifacts/sprint-38/workers/S38-T07-A1-dossier-M4.md#L161) · [T09 review:35–70](artifacts/sprint-38/reviews/S38-T09-C1-R1.md#L35)

**Phương án và khuyến nghị.** Chọn **đóng có giới hạn**, nhưng chỉ sau khi owner ghi hai mục riêng: **(1)** duyệt GAP OD-M4-04 cho S38, pin `bff84cb`/wheel `7abd4b88…07517`, revision-set trong một graph, upgrade additive/default-only và observable bắt buộc; **(2)** ký OD-M4-05 cho đúng profile đó. Trong mục (2), đề xuất ghi rõ: giữ carve-out X-01 phi production và không claim sandbox; miễn traverse **chỉ** cho journey không khai Link; chấp nhận F09 ở mức ledger/decision/outbox trong M4 và giữ phần audit đầy đủ ở trạng thái partial. Ghi giới hạn C-03, phạm vi proof tiến trình T09, hai mẫu breaking, FAIL demo chưa rerun độc lập, không wheel-pair và không reverse migration. Carve-out cũ là lựa chọn tránh ảnh hưởng máy chủ, với giảm thiểu ở host; nó không phải bằng chứng ACL và không tự chuyển sang pilot/release. [S37 plan:33–38](docs/sprint-plans/sprint-37.md#L33) · [S38 deep-review, D2/D3 và residual](artifacts/sprint-38/reviews/S38-deep-review.md)

**Đánh đổi và phụ thuộc.** Nếu mục tiêu M4 đòi traverse, audit rộng, cách ly OS hoặc wheel-pair, giữ M4 mở và bổ sung **đúng ô cần chứng minh** trên candidate/profile đã pin. Không cần chạy lại toàn bộ chỉ để ký; ngược lại, đóng rộng bằng PASS lab M2/M3 hay ghép PASS khác profile sẽ làm pilot dựa vào claim chưa có. M4 đóng là tiền đề bắt buộc của pilot GO, ngay cả khi pilot không dùng claim M4.

**Câu hỏi owner:** Có ký M4 cho đúng profile phi production nêu trên sau khi duyệt riêng GAP OD-M4-04 và ghi các giới hạn, hay có ô nào bắt buộc phải bổ sung bằng chứng trước khi ký?

## 2. OD-M5-01 — Chỉ định đối tác, con người, workload và dữ liệu

**Evidence.** T01 có hồ sơ B-01…B-12 nhưng chưa có đối tác, scope đã ký, người dùng/approver thật hay developer độc lập. T04 đã chuẩn bị bài đổi một luật và kiểm nâng cấp trong sandbox; chưa có ai ngoài nhóm tác giả thực hiện. T05 ghi 0 ở cả chín chiều thực địa, kể cả phản hồi và outcome. [S39 plan:11,21–26,30](docs/sprint-plans/sprint-39.md#L11) · [T05 dossier:41–59,138–146](artifacts/sprint-39/workers/S39-T05-A1-dossier-pilot-prep.md#L41) · [T04 DX, `5e8a656`](artifacts/sprint-39/workers/S39-T04-A1-dx-package.md)

**Phương án và khuyến nghị.** Chọn **một đối tác, một đơn vị workload, một cửa sổ**, ưu tiên luồng yêu cầu → approver độc lập → outcome đối chiếu được, gần lát cắt S38. Không mặc định đưa AI, traverse hay receiver vào đợt đầu nếu nghiệp vụ không cần. Ghi tên và tư cách đại diện của sponsor, owner dữ liệu, user/approver, operator/on-call, người có quyền dừng/mở lại, observer và developer ngoài nhóm. Chốt cùng owner dữ liệu danh mục được dùng, trường evidence tối thiểu, người được đọc, retention/export/xóa; không lưu secret hay payload thô. Sandbox DX dùng dữ liệu tổng hợp và chỉ đo điều bài tập phân biệt được: review T04 lưu ý ca A-4 chỉ thấy pending thì chưa chứng minh `reason` guard. [T01 dossier, `c161c47`, §4–§7](artifacts/sprint-39/workers/S39-T01-A1-dossier-pilot.md) · [T04 review:38–47](artifacts/sprint-39/reviews/S39-T04-C1-R1.md#L38)

**Đánh đổi và phụ thuộc.** Có thể chỉ định người và chuẩn bị scope song song với OD-M4-05. Nếu chưa có vai thật hoặc quyền dùng dữ liệu, hoãn phần live; vai synthetic và lab chỉ giúp chuẩn bị. Mở nhiều workload ngay làm khó phân biệt lỗi sản phẩm với lỗi quyền, dữ liệu hoặc môi trường. Có thể dùng chung hồ sơ phạm vi với OD-M5-02, nhưng chỉ định người/workload **không** cấp quyền chạy.

**Câu hỏi owner:** Đối tác, workload, người đại diện từng vai và danh mục dữ liệu/evidence cụ thể nào được chọn; nếu còn thiếu vai hoặc quyền, phần nào sẽ được hoãn?

## 3. OD-M5-02 — Cấp quyền rehearsal, pilot và mở lại riêng

**Evidence.** Deep-review S39 phát hiện hai đường đọc sai: mở pilot khi M4 còn mở và mở lại khi `UNKNOWN` chỉ được ghi hồ sơ. T06 R2 (`9f3a39a`) đã sửa cả hai: O-10 bắt buộc B-09/M4 đóng, còn `UNKNOWN` chưa reconcile vẫn chặn mở lại phần liên quan. T02 cũng phân biệt rollback default giữ schema sống với host restore; S38-T06 chỉ chứng minh đường đầu. [S39 deep-review:15–30](artifacts/sprint-39/reviews/S39-deep-review.md#L15) · [T06 R2:29–37](artifacts/sprint-39/reviews/S39-T06-C1-R2.md#L29) · [T02 procedure:43–61,103–129,162–185](artifacts/sprint-39/workers/S39-T02-A1-procedure-containment.md#L43)

**Phương án và khuyến nghị.** Ký **D-B rehearsal trước**, cho đúng một phạm vi, môi trường đã admit profile exact, grant ngắn hạn, fixture và đường rollback được duyệt, operator/observer/authority tách vai. Ưu tiên default rollback nếu đúng nhu cầu; nếu pilot phụ thuộc host restore, yêu cầu rehearsal chứng minh restore riêng, không dùng PASS migration thay thế. Ký **D-C pilot GO sau**, chỉ khi M4 đóng, rehearsal đã chạy và được owners xem xét, B-01…B-08 đủ cho pilot và B-10…B-12 đã xử lý theo claim áp dụng. D-D sandbox DX có quyền riêng. Khi mất quyền, xảy ra sự cố, có drift hoặc không đối chiếu được state/audit: dừng phần liên quan; chỉ mở lại sau reconcile có kết quả, kiểm lại điều kiện vào và có chấp thuận tường minh. [T05 dossier:138–146](artifacts/sprint-39/workers/S39-T05-A1-dossier-pilot-prep.md#L138) · [T03 kit:58–75,233–254](artifacts/sprint-39/workers/S39-T03-A1-field-evidence-kit.md#L58)

**Đánh đổi và phụ thuộc.** D-B/D-D có thể được cấp trước khi M4 đóng nếu thỏa quyền riêng và không claim ô chưa duyệt; chúng không mở D-C. Gộp D-B với D-C thành một quyền sẽ bỏ mất cơ hội xem kết quả containment trước khi mở pilot. Gộp quyền mở lại vào GO ban đầu sẽ làm mất kiểm soát khi trạng thái thật đã thay đổi.

**Câu hỏi owner:** Ai được cấp quyền cho từng lần rehearsal/DX/pilot, trên môi trường và cửa sổ nào, theo đường rollback nào, và ai có quyền mở lại sau khi đủ bằng chứng?

## 4. OD-M5-03 — Ký kết quả sau live, không ký trước

**Evidence.** T03 là kit thu outcome, audit đã giảm lộ, phản hồi người dùng/operator và log sự cố; T04 là bài DX; T05 là dossier bàn giao, không phải hồ sơ kết quả. Checkpoint hoặc PASS prep không thay được execution, phản hồi hoặc sự cố thực địa. [S39 plan:11,23–26,32](docs/sprint-plans/sprint-39.md#L11) · [T03 review:20–35](artifacts/sprint-39/reviews/S39-T03-C1-R1.md#L20) · [T05 dossier:41–59,144–148](artifacts/sprint-39/workers/S39-T05-A1-dossier-pilot-prep.md#L41)

**Phương án và khuyến nghị.** Chốt **mẫu đánh giá trước**, ký **kết quả sau**. Đối với từng claim: ghi outcome mong đợi so với quan sát, phiên/profile/evidence, sự cố và containment, phần chưa thu, giới hạn audit và DX; có owner nhận từng residual và điều kiện xét lại. Ký đạt trong phạm vi đủ evidence, hoặc tách phần chưa đạt/hoãn nếu thiếu bằng chứng bắt buộc. Nhật ký trống khi chưa chạy không phải “không có sự cố”; ghi nhận `UNKNOWN` không phải reconcile; một phiên DX sandbox không thay kết quả workflow tại đối tác.

**Đánh đổi và phụ thuộc.** Có thể dùng chung một buổi tổng kết rehearsal/pilot/DX nhưng giữ verdict và phạm vi từng phiên. Không gộp chữ ký OD-M5-03 với pilot GO hoặc release GO: ký trước làm mờ tiêu chí nghiệm thu, ký gộp với release bỏ qua kiểm tra evidence pilot có thực sự áp dụng cho exact release candidate hay không.

**Câu hỏi owner:** Khi có evidence live, những outcome và giới hạn nào đủ để các owner ký M5, và điều kiện nào sẽ buộc giữ M5 chưa đóng hoặc giới hạn claim?

## 5. OD-M6-01 — Chọn một profile và hợp đồng API đủ dùng

**Evidence.** Windows x64/Python 3.13/SQLite file-backed, với closure `[host]` ở lane host, có evidence scoped mạnh nhất. T04 (`f702fa5`) có **4 lane local PASS, 8 lane BLOCKED**; **17 PASS/4 BLOCKED/0 FAIL** là số case, không phải số lane. Hai spot-check S38 không thay proof release exact; Linux remote chưa chạy và cả PostgreSQL backend lẫn extra-install đều bị chặn. Inventory T02 (`c1564ec`) có 258 tên root nhưng consumer mẫu cần `invoke`/`ActionResult`, `resume` và đường wiring ngoài root. [T01 matrix:49–80](artifacts/sprint-40/workers/S40-T01-A1-matrix.md#L49) · [T04 mapping:10–34](artifacts/sprint-40/workers/S40-T04-A1-mapping.md#L10) · [T02 inventory §5–§8](artifacts/sprint-40/workers/S40-T02-A1-inventory.md)

**Phương án và khuyến nghị.** Chọn profile trên làm **ứng viên support đầu tiên**, chưa công bố hỗ trợ trước khi các lane đã cam kết chạy trên release candidate. Dùng danh sách API theo luồng author/consumer/host đã chọn; chốt một đường invoke/resume được tài liệu hóa và kiểm consumer thật. Giữ `codology.declarations` và `codology.errors` là entry riêng nếu được duyệt; ưu tiên hợp đồng lỗi curated `code`/`phase`, không mặc định hứa toàn bộ exception hierarchy. Chốt version package, format/pin và quy tắc cảnh báo + hướng dẫn migration trước khi bỏ API; chưa hứa thời hạn chưa được duyệt. Giữ wire internal; PostgreSQL D5, receiver delivery, AI mặc định/chất lượng, OS/Python chưa đo nằm ngoài cam kết ban đầu.

**Đánh đổi và phụ thuộc.** Hứa “root-only” ngay bỏ sót đường consumer cần; hứa toàn bộ deep-import đóng băng cả internals và tạo nghĩa vụ tương thích chưa có kiểm chứng. Nếu chọn profile rộng hơn, bổ sung CI và evidence theo từng ô, không suy từ `py3-none-any`, sàn Python hay lab PostgreSQL cũ. Đối chiếu với OD-M6-02 về artifact/closure và OD-M6-03 về threat profile trước khi công bố support.

**Câu hỏi owner:** Profile đầu tiên và danh sách import/error/format nào được cam kết, đường invoke/resume nào chính thức, và áp dụng chính sách version/deprecation nào?

## 6. OD-M6-02 — Chọn artifact và kênh; giữ quyền publish riêng

**Evidence.** T03 (`3cd2142`) chứng minh wheel build offline hai lượt cùng digest, closure `[host]`, admit/clean-install và tamper-reject. SBOM 44 component là bản kê draft theo lock, không phải attestation hay toàn bộ dependency thực cài. Sdist 929 file chứa cây dev nên bị `ForbiddenFile`; build được không có nghĩa được admit. Quyết định cũ có wheel + sdist + ontology archive cho **test channel nội bộ**, không cấp public publish, license hay product signing. [T03 provenance:20–36,47–69](artifacts/sprint-40/workers/S40-T03-A1-provenance.md#L20) · [Decision memory:272–279](.agents/memory/decisions.md#L272)

**Phương án và khuyến nghị.** Chọn **wheel-only làm ứng viên phân phối ban đầu qua kênh bất biến, giới hạn người nhận**; ghi rõ đây là scope M6 riêng, không viết lại quyết định test channel cũ. Chốt license/quyền phân phối, người giữ quyền ký và publish, trust anchor độc lập với payload, attestation gắn revision/digest/inventory/closure, SBOM phân biệt lock với artifact thực giao, và đầu mối kiểm dependency/license/lỗ hổng. Giữ quyền build/admit/rehearsal riêng với publish. Nếu kênh hoặc nghĩa vụ phân phối đòi sdist, sửa packaging trong thay đổi riêng, review, admit và chứng minh wheel rebuild từ sdist trên candidate mới; không nới provenance để cho qua sdist hiện tại.

**Đánh đổi và phụ thuộc.** Wheel-only giới hạn phân phối source và có thể không phù hợp nghĩa vụ pháp lý hoặc nhu cầu người nhận. Public index hoặc bundle rộng hơn làm tăng phạm vi quyền và nghĩa vụ hỗ trợ khi chưa có bằng chứng tương ứng. Có thể soạn chính sách song song với OD-M6-01/03; artifact/closure phải khớp profile, SEC-07/08 phải có disposition nhất quán, và publish thật chỉ sau release GO.

**Câu hỏi owner:** Chọn kênh, license và tập artifact nào; sdist có bắt buộc không; ai giữ trust anchor, ký và có thẩm quyền publish?

## 7. OD-M6-03 — Chốt threat profile và người chịu trách nhiệm vận hành

**Evidence.** Register T05 (`39609c9`) còn 15 finding: 1 HIGH có điều kiện, 7 MEDIUM, 7 LOW, không có CRITICAL vô điều kiện trong phạm vi đã xét. T12 sửa cách mô tả: X-01 là vector consumer **tách ACL/PID**, vẫn `NOT_CHECKED`; cùng SID/cùng tiến trình là biên tin cậy hợp tác, không phải sandbox. T06/T07 chưa diễn tập live; T08 còn 19 chỗ `CHƯA GÁN`, chưa đặt SLO/RPO/RTO. [T05 register:70–80,173–185](artifacts/sprint-40/workers/S40-T05-A1-register.md#L70) · [T12 R1, F2/F4](artifacts/sprint-40/reviews/S40-T12-C1-R1.md) · [T11 dossier:31–37,71–89](artifacts/sprint-40/workers/S40-T11-A1-dossier-go-nogo.md#L31)

**Phương án và khuyến nghị.** Với ứng viên release hẹp, chọn profile **trusted local**, ghi actor bị loại trừ và không hứa cách ly code/child không tin cậy. Nếu pilot hoặc kênh phân phối cần actor không tin cậy, không dùng carve-out M4 để hợp thức hóa: yêu cầu biên OS riêng và bằng chứng cách ly trên exact candidate trước claim đó. Ghi disposition từng SEC-01…15; ưu tiên sửa điểm phá biên đã cam kết, và chỉ chấp nhận residual bằng văn bản với owner, phạm vi, thời hạn và điều kiện tái kiểm. Phối hợp OD-M6-02 cho SEC-07/08, chốt audit/retention cho SEC-05/06. Gán on-call chính/dự phòng, incident lead, operator, observer độc lập và người ký mở lại. Diễn tập canary có điều kiện thăng/halt; tách rollback default khỏi restore dữ liệu; giữ cặp artifact/closure khi còn pending cần pin; chưa đặt ngưỡng số nếu chưa có phương pháp đo được duyệt. [T06 procedure:13–32,108–120](artifacts/sprint-40/workers/S40-T06-A1-procedure.md#L13) · [T07 procedure:73–92](artifacts/sprint-40/workers/S40-T07-A1-procedure.md#L73) · [T08 runbook:24–48,168–182](artifacts/sprint-40/workers/S40-T08-A1-runbook.md#L24)

**Đánh đổi và phụ thuộc.** Tin cậy local giảm bề mặt phải chứng minh nhưng loại trừ deployment cần cách ly. Nếu đối tác không đáp ứng giả định đó, thu hẹp triển khai hoặc chứng minh profile khác; không hạ severity bằng cách đổi nhãn. Không chạy live khi chưa có phê duyệt, PREREQ, người trực và candidate pin. Thứ tự đúng là **approval/PREREQ → live và đóng băng evidence → review độc lập → checkpoint riêng sau PASS**, không lấy checkpoint prep thay lượt live. [T11 dossier:130](artifacts/sprint-40/workers/S40-T11-A1-dossier-go-nogo.md#L130)

**Câu hỏi owner:** Actor nào nằm trong biên hỗ trợ, finding nào phải sửa trước GO, residual nào được nhận có điều kiện, và ai chịu trách nhiệm khi canary dừng hoặc cần restore/mở lại?

## 8. OD-M6-04 — Chốt chính sách baseline trước; ký release sau cùng

**Evidence.** T10 (`6ec865a`) mới có phương pháp và khung 14 chiều, 12 invariant; A/B đều `NOT EVALUATED`, và I-08/I-09 của Codology còn GAP. T12 (`3137940`) sửa R-08: chạy baseline là một lựa chọn owner có thể đặt làm điều kiện, **không** là gate mặc định; thiếu baseline phải ghi rõ và không suy ưu thế. Các cổng exact candidate, pilot, support, risk và quyền phát hành vẫn giữ nguyên. [Tiêu chí §83–86](docs/official/17-evaluation-and-success-criteria.md#sec-83) · [T10 comparison:21–44,170–177](artifacts/sprint-40/workers/S40-T10-A1-comparison.md#L21) · [T11 dossier:127,130–131](artifacts/sprint-40/workers/S40-T11-A1-dossier-go-nogo.md#L127)

**Phương án và khuyến nghị.** Tách **R-04** khỏi **R-08**. Với release hẹp không dựa vào tuyên bố ưu thế, khuyến nghị owner ghi disposition A/B `NOT EVALUATED`, không công bố ưu thế về DX/effort/runtime/portability, và chỉ miễn phần so sánh còn thiếu nếu chính sách cho phép. Nếu lý do phát hành hoặc claim công bố dựa vào ưu thế, khóa trước baseline A (Python/SQLAlchemy/services), B (Semantic Web + app logic) và C trên cùng yêu cầu, fixture, invariant và môi trường; dùng baseline có chất lượng thực và đánh giá correctness/security trước DX. Dù chọn cách nào, không dùng disposition baseline để bỏ qua gap correctness/security bắt buộc trên chính candidate.

**Đánh đổi và phụ thuộc.** Bắt chạy A/B cho mọi trường hợp có thể trì hoãn release mà không giải quyết các blocker an toàn hiện tại; bỏ so sánh nhưng vẫn quảng bá ưu thế thì không có căn cứ. R-08 chỉ xét sau khi M4 đóng đúng scope, pilot đã có kết quả được ký và áp dụng cho claim release, OD-M6-01/02/03 đầy đủ, CI/diễn tập áp dụng đạt trên candidate pin lại, release notes khớp artifact và quyền publish sẵn sàng. Quyền production vẫn là quyết định khác. [S40 plan:7,11,34–39](docs/sprint-plans/sprint-40.md#L7) · [T12 R1, F1 và kiểm không hồi quy](artifacts/sprint-40/reviews/S40-T12-C1-R1.md)

**Câu hỏi owner:** Baseline nào là điều kiện cho claim hoặc release nào, phần thiếu nào được ghi nhận mà không tuyên bố ưu thế, và khi đủ các cổng còn lại, owner có ký cho đúng revision/digest và phạm vi nào?

## Thứ tự ký và phần có thể gộp

| Thứ tự | Có thể gộp hồ sơ | Phải tách; rủi ro nếu đảo |
|---|---|---|
| **1. Duyệt GAP OD-M4-04 S38 → OD-M4-05** | Một phiên và một văn bản, hai mục quyết định truy được. OD-M5-01 có thể chuẩn bị song song. | Không đóng M4 trước khi khóa profile/observable. Không ký D-C trước M4: bỏ claim B-10…B-12 không gỡ B-09. |
| **2. OD-M5-01 → quyền riêng D-B / D-D → D-C của OD-M5-02** | Chung phụ lục vai, workload, dữ liệu và giới hạn. D-B và D-D không cần chờ nhau nếu đủ cổng riêng. | Ký quyền diễn tập và sandbox tách khỏi GO pilot. D-C đến sau M4 và sau khi xem evidence rehearsal; đảo thứ tự biến containment chưa thử thành giả định an toàn. |
| **3. Live hợp lệ → OD-M5-03** | Một dossier tổng kết, nhưng ghi kết quả và residual riêng từng phiên. | Không ký kết quả cùng GO ban đầu hoặc dùng nó làm release GO. Ký ngược biến mục tiêu và form trống thành evidence thực địa. |
| **4. Song song: OD-M6-01 + OD-M6-02 + OD-M6-03 + R-04** | Một gói chính sách release, chữ ký riêng theo chủ support, release, security/vận hành và đánh giá. Có thể chuẩn bị trước khi M5 đóng. | Chốt tương thích giữa profile, artifact và threat model **trước** khi pin candidate/chạy R-07. Đảo thứ tự buộc kiểm lại hoặc tạo PASS trên artifact/profile không được hứa. Chính sách kênh/ký không cấp quyền publish. |
| **5. R-07 → R-08 của OD-M6-04** | Dossier R-08 dẫn các quyết định và evidence đã ký; không cần ký lại chính sách không đổi. | R-08 là chữ ký release riêng trên exact candidate, sau evidence pilot và live/CI áp dụng; production tách riêng. Ký trước rồi bổ sung evidence sau làm mất ý nghĩa sign-off trên đúng snapshot. |

**Bước tiếp theo có giá trị nhất:** trình owner một phiếu OD-M4-05 gồm hai mục ký — duyệt GAP profile S38 và disposition từng ô còn mở — kèm T07 + T08 + T09. Song song, chuẩn bị danh sách chỉ định OD-M5-01; không gắn quyền chạy hoặc phát hành vào hai hồ sơ này.
