# Dossier pilot mức chuẩn bị — đối chiếu T01–T04, coverage thực địa = 0, bàn giao owner theo OD-M5-03 (Sprint 39)

- **Task / attempt / agent:** S39-T05 / S39-T05-A1 / `S39T05Dossier` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-39.md` T05 (`:25`) + OD-M5-01/02/03 (`:29-31`) + đầu ra prep T01–T04 đã review/commit + dossier S38 (`artifacts/sprint-38/workers/S38-T07-A1-dossier-M4.md`, gồm GAP OD-M4-04 ở T08 và evidence bổ sung T09)
- **Base:** `5e8a65671ee7e8cff333e67cf6d157d7be45cc93` (`5e8a656`, S39-T04)
- **Phạm vi dossier:** chỉ ở mức chuẩn bị. Không mở pilot, không live, không rehearsal, không thu evidence thực địa, không chạy phiên DX, không quyết thay owner theo OD-M5-01/02/03, không tự đóng M4 theo OD-M4-05, không làm S40.

## Verdict dossier: NO-GO (mức chuẩn bị)

**Phần chuẩn bị đã đủ để bàn giao owner quyết định; pilot vẫn NO-GO.** Bốn đầu ra prep T01–T04 đã đóng băng, review độc lập PASS và commit/push (§2), nên owner có đủ hồ sơ trên giấy để xét từng quyết định ở §7. Nhưng **coverage thực địa bằng đúng 0** ở mọi chiều: chưa đối tác, chưa người tham gia thật, chưa môi trường/quyền pilot, chưa rehearsal, chưa phiên workflow thật, chưa phiên DX thật, chưa pilot profile được pin/admit (§3). Mọi BLOCKER B-01..B-12 vẫn mở trong nguồn đã đọc (§4), tiền đề M4 vẫn **MỞ** chờ OD-M4-05 kèm GAP OD-M4-04 chưa duyệt cho phạm vi S38, F09 giữ **partial**, X-01 giữ `NOT_CHECKED`, traverse chưa chạy trên candidate đã pin. Rollback/containment sẵn sàng **ở mức thủ tục** (procedure T02 đủ entry/checklist/halt trên semantics S38-T05/T06) chứ chưa sẵn sàng ở mức thực thi (§5).

Dossier này bàn giao quyết định cho owner theo OD-M5-03: các lựa chọn là **GO rehearsal**, **GO pilot**, **GO phiên DX ở mức sandbox**, hoặc **dừng/hoãn giữ NO-GO** — kèm điều kiện tiên quyết của từng lựa chọn (§7). Worker không chọn thay lựa chọn nào, không điền tên người/tổ chức vào ô trống, không suy diễn GO từ PASS của prep hay PASS lab S38.

## 1. Nguồn ràng buộc

- **OD-M5-01** (`docs/sprint-plans/sprint-39.md:29`): owner chỉ định đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call và developer độc lập; chốt use case, người tham gia, workload và cách giảm lộ/lưu evidence. Chưa có người hoặc tư cách đại diện thì không mở pilot.
- **OD-M5-02** (`docs/sprint-plans/sprint-39.md:30`): owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại. Tách quyền rehearsal khỏi quyết định GO pilot; sự cố/quyền mất thì dừng, chỉ mở lại khi người có thẩm quyền chấp thuận.
- **OD-M5-03** (`docs/sprint-plans/sprint-39.md:31`): các owner xác nhận disposition sự cố, kết quả và giới hạn; pilot GO không phải release GO hoặc production GO. Dossier này là đầu vào chuẩn bị cho disposition đó; disposition của chính prep ghi ở đây là **NO-GO**, chưa có kết quả pilot/sự cố pilot nào để disposition.
- **Yêu cầu roadmap** (`docs/sprint-plans/sprint-39.md:11`): đối tác và người tham gia thật ký phạm vi/quyền/trách nhiệm/thời gian/dừng-mở lại; môi trường/dữ liệu/workload được phép; job kỹ thuật không tương tác, người thật chỉ làm nghiệp vụ/vận hành/phản hồi/phê duyệt thật; developer ngoài nhóm tác giả thêm/sửa nghiệp vụ từ tài liệu và kiểm triển khai/nâng cấp an toàn; chỉ đóng khi owner liên quan ký kết quả.
- **Đề xuất chờ duyệt** (`docs/sprint-plans/sprint-39.md:13`): pilot giới hạn theo workload/tổ chức đã chọn, quyền ngắn hạn, bật từng phạm vi có kiểm soát. Không lấy số thời gian/lưu lượng/retention/capacity/SLO/RPO/RTO làm gate khi chưa có điều kiện đo và owner duyệt — dossier này không đặt gate số nào.
- **Tiền đề S38:** sprint-39 ghi phụ thuộc "S38 đã duyệt" (`docs/sprint-plans/sprint-39.md:7`), nhưng nguồn S38 tại base vẫn ghi **S38 HOÀN TẤT (9/9) với M4 MỞ — chờ owner duyệt riêng theo OD-M4-05** (`docs/sprint-plans/sprint-38.md:7`). Dossier giữ nguyên trạng thái đó (BLOCKER B-09, §4.2), không tự nâng M4 thành đã duyệt.

## 2. Đối chiếu phạm vi prep T01–T04

| Task | Đầu ra prep (đã đóng băng) | Nội dung chính | Review độc lập | Commit (worker, scoped 2 paths) |
| --- | --- | --- | --- | --- |
| S39-T01 Hồ sơ mở pilot | `S39-T01-A1-dossier-pilot.md` (156 dòng) + record | Verdict NO-GO; profile exact lab S38 tách khỏi pilot profile chưa lập; ma trận F13/F08/F09(partial)/F12 → claim pilot; vai/quyền/dữ liệu dự kiến; điều kiện dừng/mở lại dự thảo; sổ BLOCKER B-01..B-12; trình tự GO 8 bước | `S39-T01-C1-R1.md` **PASS** vòng 1 | `c161c47` |
| S39-T02 Diễn tập containment (PREP ONLY) | `S39-T02-A1-procedure-containment.md` (240 dòng) + record | Entry E-1..E-12; kịch bản Bước 0–8 gắn 28 nhãn `PREREQ-LIVE`; giữ pending/pin; reconcile UNKNOWN ba nhánh theo S38-T05; rollback hai đường theo S38-T06; checklist C-1..C-14; quyết định mở lại; halt H-1..H-10; evidence tối thiểu của lần chạy | `S39-T02-C1-R1.md` **PASS** vòng 1 | `27bd809` |
| S39-T03 Thu evidence thực địa (PREP ONLY) | `S39-T03-A1-field-evidence-kit.md` (325 dòng) + record | Phân vai người thật vs job kỹ thuật; mở phiên O-1..O-12 (24 nhãn `PREREQ GO OD-M5-02`); form outcome trace F13/F08/F09/F12; template audit giảm lộ; form phản hồi; log sự cố I-1..I-10; halt khớp T02; đóng phiên CL-1..CL-14; ánh xạ B-01..B-12 | `S39-T03-C1-R1.md` **PASS** vòng 1 | `38b929a` |
| S39-T04 Kiểm DX ngoài nhóm (PREP ONLY) | `S39-T04-A1-dx-package.md` (297 dòng) + record | PREREQ-DX DX-1..DX-6 (22 nhãn); brief đóng D-01..D-16 cấm đọc `src/`/`tests/`/`artifacts/`; bài tập Phần A một luật biên + Phần B verify deploy/upgrade trace S38-T06; sandbox bounds + cấm dữ liệu pilot; form/thang G-1..G-6; halt H-DX-1..H-DX-10 khớp T02; ánh xạ B-01..B-12 | `S39-T04-C1-R1.md` **PASS** vòng 1 (2 INFO) | `5e8a656` |

Đối chiếu chéo giữa bốn đầu ra (đối chiếu này là công việc của T05, không có ở task trước):

- **Khớp về thứ tự và tách quyết định:** trình tự 8 bước của T01 §7 khớp entry của T02 (quyền rehearsal riêng trước, GO pilot riêng sau), khớp mở phiên của T03 (GO OD-M5-02 trước mọi thu evidence) và khớp DX-1..DX-6 của T04 (chỉ định developer + phê duyệt sandbox tách khỏi GO pilot). Không đầu ra nào trình bày rehearsal/DX là thay thế quyết định GO pilot.
- **Khớp về sổ BLOCKER:** cả T02 §10, T03 §12, T04 §12 đều ánh xạ đủ B-01..B-12 về đúng mục bị chặn của mình và đều ghi mọi BLOCKER vẫn mở; không ô nào tự đóng.
- **Khớp về halt:** halt của T03 (§9) và T04 (H-DX, §10) trace về H-1..H-10 của T02 §8; nguyên tắc "chạm điều kiện dừng thì halt, không tự mở lại" nhất quán cả ba.
- **Khớp về giới hạn claim:** cả bốn giữ F09 partial, X-01 `NOT_CHECKED`, traverse chưa claim; T03 ghi tường minh F12 thuộc T04 (không claim F12 qua form T03), T04 chỉ claim F12 ở mức sandbox kèm tuyên bố tiền đề DX-5.
- **Không gate số:** cả bốn đều không đặt ngưỡng thời gian/lưu lượng/SLO/RPO/RTO, đúng `:13`.
- **Điểm chưa có đầu ra nào tự xử lý được (đúng thẩm quyền):** pilot profile exact tại môi trường thật (T01 ghi BLOCKER B-06, T02 E-6, T03 O-5, T04 DX-2 chỉ ở mức sandbox), cơ chế cô lập cụ thể tại môi trường thật (T02 Bước 2 chỉ định nghĩa quan sát kỳ vọng), cơ chế job kỹ thuật xuất snapshot/audit tại môi trường pilot (T03 O-6). Ba điểm này là ô owner vận hành phải chốt trong quyết định tương ứng ở §7, không phải thiếu sót của prep.

## 3. Coverage thực địa = 0 (nói rõ)

Bảng dưới đây đếm **thực địa** (người/môi trường/quyền thật tại đối tác), không đếm lab S38 và không đếm artifact prep. Mọi dòng đều bằng 0 tại base `5e8a656`:

| Chiều thực địa | Đã có ở mức prep/lab | Số lượng thực địa |
| --- | --- | --- |
| Đối tác và use case/workload đã ký | Dự thảo hồ sơ T01 §4–§5 | **0** |
| Môi trường pilot đã phê duyệt + pilot profile pin/admit tại đó | Profile lab S38 exact (T01 §2) | **0** |
| Quyền pilot/quyền rehearsal đã cấp | Ma trận quyền dự kiến T01 §4; entry E-1/DX-2 chỉ là checklist | **0** |
| Phiên rehearsal containment đã chạy | Procedure T02 (chưa thực thi bước live nào) | **0** |
| Người dùng/người phê duyệt thật đã tham gia workflow | Form và phân vai của kit T03 (bản trống) | **0** |
| Operator/on-call thật đã thực thi containment/rollback | Phân vai T02 §2 (chưa chỉ định người) | **0** |
| Developer độc lập ngoài nhóm tác giả đã làm bài | Gói bài tập T04 (chưa có developer, sandbox chưa tạo) | **0** |
| Bản ghi outcome/audit/phản hồi thực địa đã thu | Mẫu form T03 §5–§7 (trống) | **0** |
| Sự cố pilot đã xảy ra/đã disposition | Log sự cố mẫu T03 §8 (trống); disposition thuộc OD-M5-03 sau live | **0** |

Hệ quả bắt buộc: không claim pilot nào ở cột phải của ma trận T01 §3 đã có hiệu lực. Evidence lab S38 (admission `12 PASS`; T02 `12+1`, T03 `46+1`, T04 `26+1`, T05 `21+1`, T06 `23+1`, T09 `20+1`, mỗi report kèm 1 `NOT_CHECKED` ko-acl) là bằng chứng có biên trên candidate đã pin — roadmap (`:11`) cấm dùng nó thay bằng chứng thực địa có người và môi trường thật, và dossier này không đếm nó vào coverage thực địa.

Giới hạn của khẳng định "bằng 0": kết luận theo nguồn trong repo tại base. Nếu owner đã có quyết định/chỉ định ngoài repo, chúng phải được ghi vào repo/plan thì mới truy được và mới mở khoá BLOCKER tương ứng (như T01 §8 đã nêu) — dossier không giả định sự tồn tại đó.

## 4. Sổ các hạng mục còn mở

### 4.1 BLOCKER B-01..B-12 (mở khoá bằng quyết định owner, không bằng prep)

| ID | BLOCKER | Chặn | Mở khoá bằng |
| --- | --- | --- | --- |
| B-01 | Đối tác, use case, workload chưa chỉ định (OD-M5-01) | Mọi pilot profile và điểm chọn (T02–T04) | Owner chỉ định đối tác/use case/workload/giảm lộ-lưu evidence |
| B-02 | Sponsor nghiệp vụ chưa chỉ định/ký phạm vi (OD-M5-01) | Phạm vi rehearsal/pilot, ký outcome (T03, T05) | Chỉ định sponsor và ghi nhận ký phạm vi |
| B-03 | Owner dữ liệu chưa chỉ định; danh mục dữ liệu/giảm lộ/retention/export/xóa chưa chốt (OD-M5-01) | Fixture, trường evidence được lưu (T02–T05) | Chỉ định owner dữ liệu và duyệt danh mục |
| B-04 | Operator/on-call và authority dừng/mở lại chưa chỉ định (OD-M5-01/02) | Mọi bước live containment và mở lại (T02, T03) | Chỉ định bằng tên/vai, có mặt trong cửa sổ |
| B-05 | Người tham gia thật chưa có (người dùng, phê duyệt, developer độc lập); tư cách đại diện chưa xác lập (OD-M5-01) | Workflow/phê duyệt thật (T03), phiên DX (T04) | Chỉ định người thật và vai đại diện từng người |
| B-06 | Môi trường pilot chưa phê duyệt; pilot profile exact chưa lập/admit (OD-M5-02) | Preflight, rollback/restore, mọi claim trên môi trường thật (T02–T04) | Owner vận hành phê duyệt môi trường và pin pilot profile tại đó |
| B-07 | Quyền pilot/rehearsal chưa cấp/duyệt; tách rehearsal khỏi GO; cơ chế credential/secret và AI principal chưa chốt (OD-M5-02) | Bật bất kỳ phạm vi thật nào (T02–T04) | Duyệt ma trận quyền và cấp theo cửa sổ đã ký |
| B-08 | Điều kiện dừng/mở lại và cửa sổ thời gian chưa ký (OD-M5-02); T01 §5/T02 §7–§8 mới là dự thảo trên nguồn | Halt/mở-lại hợp lệ (T02, T03) | Owners ký điều kiện dừng/mở lại, cửa sổ, authority mở lại |
| B-09 | Tiền đề S38/M4 chưa truy được là đã duyệt: M4 MỞ chờ OD-M4-05, GAP OD-M4-04 cho S38, 6 điều kiện dossier S38 §6 chưa chốt (§4.2) | **Pilot GO (D-C)** và dùng claim M3/M4 cho pilot (T02–T04) | Owner đóng M4 riêng theo OD-M4-05 + duyệt GAP OD-M4-04 cho S38; waive/chạy bù chỉ có hiệu lực như một phần của quyết định đóng M4 đó, không mở pilot khi M4 còn MỞ |
| B-10 | Phạm vi F09 audit cho pilot chưa chốt: audit mọi cửa/attempt, correlation, export/retention/tamper-evidence (chi tiết §4.3) | Ký checklist audit của T02/T03; evidence cho OD-M5-03 | Owner dữ liệu/vận hành chốt phạm vi audit tối thiểu |
| B-11 | X-01 KO-ACL trên môi trường pilot chưa kiểm (`NOT_CHECKED` mọi lane S38+T09) | Claim F08 pilot ở bề mặt ACL (T03) | Kiểm ACL/PID-separated trên pilot host, hoặc owner ký chấp nhận residual risk cho pilot |
| B-12 | Traverse chưa chạy trên candidate đã pin | Journey pilot dùng traversal (claim F13 pilot ở T03) | Chốt journey có/không dùng traverse; chạy bù trên pilot profile hoặc waive tường minh |

### 4.2 Tiền đề M4 MỞ và GAP OD-M4-04 (thành phần của B-09)

- **M4 MỞ:** `docs/sprint-plans/sprint-38.md:7` — S38 hoàn tất 9/9 về lane nhưng "M4 MỞ — chờ owner duyệt riêng theo OD-M4-05 (dossier T07 + gap T08 + evidence T09); không mở pilot". PASS từng lane không tự đóng M4.
- **GAP OD-M4-04 cho phạm vi S38:** quyết định truy được mang nhãn OD-M4-04 (`docs/sprint-plans/sprint-37.md:38`) là duyệt bump launcher pin `omp/19.2.1 → 19.4.11` trong S37-T02-R2; dòng OD-M4-04 ở `docs/sprint-plans/sprint-38.md:33` chỉ nêu yêu cầu xác lập profile/candidate/vector/observable. Vì vậy profile S38 ghi **GAP chưa duyệt** (dossier S38 §6, qua T08) — phải được duyệt riêng cho S38 hoặc thay bằng giá trị/evidence thay thế trước khi đóng M4.
- **Sáu điều kiện owner chưa chốt để đóng M4** (dossier S38 §6, OD-M4-05): (1) chấp nhận carve-out X-01 `NOT_CHECKED` là đủ hoặc yêu cầu kiểm ACL trước khi đóng; (2) waive traverse theo contract §6.4 hoặc yêu cầu chạy bù trên candidate tích hợp; (3) chốt phạm vi F09 tối thiểu cho M4 (lớp observer như S38 hay audit mọi cửa/attempt + export/retention); (4) ghi nhận residuals R2–R7 là đủ cho phạm vi M4 đề xuất hoặc chỉ định ô chạy bù; (5) ký phê duyệt M4 riêng sau dossier; (6) duyệt riêng GAP OD-M4-04 cho S38 gồm việc revision-set một graph thay wheel-pair.
- **Residuals R2–R7 xuyên suốt** (dossier S38 §5; R1 là X-01, xem §4.3): R2 C-03 structural (không PID-separated file-open trace); R3 same-process host parent (bằng chứng "cài sạch" gồm candidate installed + child probe + staged digest + diff trống); R4 breaking coverage chỉ 2 mẫu (definition-version, codec); R5 FAIL demo T03–T06 đối chiếu nội bộ, không rerun độc lập (ngoại lệ T02); R6 traverse chưa chạy, paired artifact là revision-set trong một graph file, exact-resolve sau COMMITTED stale theo thiết kế, handle TTL không vector đồng hồ thật, AI resume host-operated, approver là principal thay người thật; R7 scratch/env staged dưới `.tmp/` trong checkout, live AI rerun cần env/key. Mọi residual được khai đúng và giảm thiểu có bằng chứng, nhưng **không** residual nào suy diễn thành PASS.

### 4.3 F09 partial, X-01 và traverse (giữ nguyên trạng thái, không nâng)

- **F09 — audit/provenance: partial.** Observer độc lập đã đối chiếu ledger/decision/outbox và bất biến state dưới deny/replay/upgrade ở mọi lane lab; quyết định tạo đúng 1 decision, deny không tạo decision/mutation. Chưa thiết lập: audit mọi cửa/attempt (read/invoke/decide deny), schema+correlation actor–tenant–revision–outcome như audit trail, retention/redaction/export, tamper-evidence, provenance giải thích quyết định. Kit T03 §6 và checklist C-9/C-10 của T02 ghi gap này tường minh; phạm vi tối thiểu cho pilot là B-10.
- **X-01 KO-ACL: `NOT_CHECKED`.** `ko-acl-direct-file-access` là `NOT_CHECKED` (carve-out OD-M4-03, accepted residual risk phi production) trong mọi report PASS T02–T06 và T09; `verdict_scope` loại trừ tường minh. Không lane nào claim consumer cùng SID không mở trực tiếp DB/authority. Giảm thiểu ở tầng host (child không nhận handle DB/credential, env allowlist) không phải kiểm chứng ACL (B-11).
- **Traverse: chưa chạy trên candidate đã pin.** Contract §6.4: hành trình đã pin không khai Link nên traverse không xuất hiện trong discover; read/resolve có bằng chứng lab nhưng không đủ cho journey dùng traversal. Phải waive theo contract hoặc chạy bù (B-12); T04 xác nhận bài tập của mình không dùng traversal nên nằm ngoài phạm vi đó, không suy diễn PASS.

### 4.4 Sự cố

Chưa có sự cố pilot nào vì chưa có pilot (coverage = 0, §3) — không có gì để disposition theo OD-M5-03 ở cấp pilot. Hệ quả vận hành của mọi sự cố/deny/revoke trong lần live đầu tiên (rehearsal hoặc pilot) đi theo đường đã soạn: halt theo T02 §8/T03 §9, log/phân loại theo T03 §8, mở lại chỉ bằng entry lại + chấp thuận tường minh của authority (T02 §7). Disposition cuối thuộc owner theo OD-M5-03 sau khi có lần live thật; dossier prep này không tự disposition thay.

## 5. Rollback/containment: sẵn sàng ở mức thủ tục

**Kết luận mức sẵn sàng:** procedure đủ độ chi tiết để một assignment live (route F cho rehearsal) chạy mà không phải soạn lại; mức thực thi bằng 0 cho tới khi entry được ký (§3). Đây là hai mức khác nhau và dossier không trộn chúng.

Điểm tựa semantics từ lab S38 đã review:

- **Reconcile UNKNOWN (S38-T05):** ba nhánh — (1) record khớp execution đã commit: replay trả cùng execution, không double-commit; (2) không có stored execution (invoke rollback sạch): chỉ retry cùng `request_key` một lần khi kịch bản cho phép; (3) không phân định được: giữ `UNKNOWN` treo có hồ sơ, chặn mở lại phần liên quan, không suy đoán — ghi hồ sơ treo hay disposition residual không thay thế reconcile có kết quả ở nhánh (1)/(2) và không gỡ chặn mở lại. T02 Bước 4 áp đúng ba nhánh này kèm log tối thiểu theo `request_key`.
- **Default rollback (S38-T06):** đường (a) giữ schema sống tiến hoá thật, pending pin `2.0.0` sống qua migration additive và commit đúng một lần, gate binding cũ bị từ chối đúng mã; **không** restore DB cũ đè file sống — rollback theo nghĩa T06 không phải host restore. Hai đổi breaking mẫu bị chặn tại preflight.

Procedure T02 trên điểm tựa đó:

- **Cửa vào:** E-1..E-12 (quyền rehearsal riêng tách khỏi GO pilot; operator/authority/observer chỉ định bằng tên; điểm chọn duy nhất; fixture thuộc danh mục đã duyệt; pilot profile pin + admission tại môi trường rehearsal; điều kiện dừng/halt đã ký; đường rollback chốt trước; phạm vi audit đã chốt hoặc gap ghi tường minh; tiền đề claim đã disposition; trailer đã chọn trước; xác nhận halt của ba vai). Chưa thỏa một ô thì ghi `BLOCKED`, không chạy một phần rồi bù sau.
- **Kịch bản:** Bước 0 preflight chỉ đọc + baseline observer → Bước 1 dừng tiếp nhận trong điểm chọn → Bước 2 cô lập theo cơ chế owner vận hành đã duyệt (prep chỉ định nghĩa quan sát kỳ vọng: deny không mutation/decision/lộ nội dung) → Bước 3 đóng băng pending/pin → Bước 4 reconcile UNKNOWN → Bước 5 rollback/restore đúng một đường đã ký → Bước 6 checklist dữ liệu/audit → Bước 7 mở lại phạm vi rehearsal chỉ khi §6 thỏa + authority chấp thuận tường minh → Bước 8 teardown/niêm phong hồ sơ. Mở lại rehearsal tường minh **không phải** GO pilot.
- **Hai đường Bước 5:** (a) default rollback T06 — có semantics lab chống lưng; (b) host restore từ rollback point — **ngoài claim T06**, chính rehearsal live là nơi phải chứng minh nó với baseline kỳ vọng ghi trước khi chạy; snapshot không khớp là halt, không restore lần hai tự ý. Nếu owner chỉ duyệt đường (a) thì rehearsal không được trình bày là đã chứng minh restore.
- **Chặn mở lại:** checklist C-1..C-14 observer ký từng dòng (toàn vẹn dữ liệu, không double-commit theo `request_key`, không mutation nửa vời, mọi UNKNOWN đã reconcile có kết quả ở nhánh (1)/(2) — UNKNOWN treo đã ghi hồ sơ vẫn chặn mở lại phần liên quan và không tính là đã disposition để mở lại, pending/pin nguyên vẹn, quyết định đúng một lần, cô lập có hiệu lực, rollback đúng đường, audit đối chiếu ở phạm vi đã chốt, correlation, không lộ dữ liệu cấm, profile không trôi, quyền còn hiệu lực, không rò rỉ xuyên phạm vi). Dòng trống/gap chưa disposition thì giữ dừng; riêng UNKNOWN chưa reconcile xong không được disposition thành residual để mở lại.
- **Halt:** H-1..H-10 — bất kỳ vai nào cũng halt được; halt nghĩa là dừng mutation, bảo toàn dữ liệu/audit, ghi halt log, không tự khôi phục tiếp nhận; tiếp tục sau halt chỉ bằng entry lại toàn bộ E-1..E-12 + chấp thuận tường minh, kết quả ghi `HALTED`/`BLOCKED`, không ghi PASS.
- **Evidence tối thiểu của lần chạy:** quyền rehearsal đã ký, danh sách vai, điểm chọn/fixture, manifest pilot profile, lựa chọn đường + digest rollback point, baseline và snapshot từng bước, danh sách pending đóng băng, log reconcile, checklist đã ký, halt log, quyết định mở lại/giữ dừng, xác nhận teardown/thu hồi quyền — trường lưu theo danh mục B-03.

Khoảng trống thủ tục còn lại đều thuộc ô owner vận hành/dữ liệu phải chốt khi cấp quyền (cơ chế cô lập cụ thể, kênh job kỹ thuật xuất snapshot/audit, đường restore (b) nếu chọn) — prep cố ý không tự chế cơ chế. Halt của T03/T04 trace về cùng bảng H này ở mức phiên của mình.

## 6. Trách nhiệm (chưa có người đảm nhiệm — chờ OD-M5-01/02 chỉ định)

| Vai trò trách nhiệm | Nội dung trách nhiệm chính | Trạng thái tại base |
| --- | --- | --- |
| Owner nghiệp vụ / sponsor | Ký phạm vi, use case, outcome; cùng các owner disposition kết quả theo OD-M5-03 | **Chưa chỉ định** (B-01/B-02) |
| Owner dữ liệu | Duyệt loại dữ liệu, giảm lộ, trường evidence được lưu, retention/export/xóa | **Chưa chỉ định** (B-03) |
| Owner vận hành / operator-on-call đại diện | Duyệt môi trường/quyền cơ chế; thực thi dừng tiếp nhận, cô lập, rollback/restore trong cửa sổ đã ký | **Chưa chỉ định** (B-04/B-06/B-07) |
| Authority dừng/mở lại | Chấp thuận mở lại tường minh sau sự cố/halt; không mở lại thay thẩm quyền owner khác | **Chưa chỉ định riêng bằng tên** (B-04/B-08) |
| Người dùng và người phê duyệt thật của đối tác | Chạy workflow nghiệp vụ thật trong scope; decide bởi principal riêng, tách khỏi người khởi tạo | **Chưa có người/tư cách** (B-05) |
| Developer độc lập ngoài nhóm tác giả | Làm bài T04 từ tài liệu đóng; ghi trợ giúp thực chất; không chạm dữ liệu pilot | **Chưa chỉ định** (B-05, DX-1) |
| Observer độc lập (rehearsal/phiên thu/DX) | Chỉ đọc, ký checklist/snapshot; không mutation, không ký thay phần việc của mình | **Chưa chỉ định** (B-04; E-3/DX-3) |
| Người giữ evidence / lập dossier sau live | Đối chiếu hồ sơ phiên đã giảm lộ, trình owners disposition theo OD-M5-03 | Assignment live riêng sau GO; prep này không tự đảm nhiệm vai pilot |

Nguyên tắc phân quyền giữ từ T01 §4: người khởi tạo ≠ người phê duyệt; quyền rehearsal tách khỏi GO pilot; quyền ngắn hạn theo cửa sổ đã ký, hết hạn không tự gia hạn; credential chỉ fingerprint trong evidence; job kỹ thuật không tương tác, người thật không làm thay bước kỹ thuật.

## 7. Bàn giao owner theo OD-M5-03: các quyết định cần và điều kiện của từng quyết định

Dossier này **không quyết thay**. Owner chọn một trong các quyết định dưới đây (hoặc kết hợp theo thứ tự phụ thuộc) và ghi quyết định vào repo/plan để truy được; mỗi quyết định cần nêu tên/vai người ký, phạm vi và cửa sổ. Prep T01–T04 là hồ sơ kèm theo cho mọi quyết định, không phải bằng chứng thay quyết định.

| # | Quyết định cần | Ai quyết (vai, chưa có tên) | Điều kiện tiên quyết | Nếu quyết định được cấp thì mở khoá | Nếu không cấp |
| --- | --- | --- | --- | --- | --- |
| D-A | **Đóng tiền đề M4**: quyết theo OD-M4-05 và duyệt GAP OD-M4-04 cho phạm vi S38, hoặc chỉ định tường minh ô nào waive/ô nào chạy bù **trong chính quyết định đóng M4 đó** (6 điều kiện §4.2) — waive/chạy bù không phải đường mở pilot khi M4 vẫn MỞ | Owner M4 theo OD-M4-05 | Không (quyết định tiền đề, có thể làm trước mọi quyết định pilot) — nhưng D-A đã cấp là tiền đề bắt buộc của D-C (§7, ghi chú dưới) | B-09 ở phần phạm vi đã chốt; claim M3/M4 dùng cho pilot có trạng thái duyệt truy được | Pilot giữ **NO-GO** — không có đường đi tiếp khi thiếu ô M4: không mở pilot và không dùng claim M3/M4 cho pilot; không claim một ô không thay thế đóng M4. Rehearsal (D-B) và DX (D-D) chỉ chạy theo quyền riêng OD-M5-02/OD-M5-01 tương ứng nếu được cấp, không thay thế D-A và không mở khoá pilot |
| D-B | **GO rehearsal**: cấp quyền rehearsal riêng theo OD-M5-02 để chạy một lần diễn tập containment bằng procedure T02 (assignment live route F riêng) | Owners nghiệp vụ/dữ liệu/vận hành; operator + authority + observer được chỉ định bằng tên | E-1..E-12 thỏa cho lần chạy cụ thể: điểm chọn, fixture thuộc danh mục B-03, pilot profile pin/admit tại môi trường rehearsal (B-06), đường rollback (a)/(b) đã chốt (E-8), điều kiện dừng/halt đã ký (B-08) | B-06/B-07/B-08 ở phạm vi rehearsal; rehearsal chạy và tạo evidence §5 đầu tiên | Containment vẫn chỉ ở mức thủ tục; coverage thực địa giữ 0; không được suy diễn "đã diễn tập" từ procedure |
| D-C | **GO pilot**: mở pilot giới hạn theo phạm vi/workload/cửa sổ đã ký để thu evidence thực địa bằng kit T03 | Owners nghiệp vụ/dữ liệu/vận hành ký phạm vi/quyền/dừng-mở lại; sponsor ký outcome kỳ vọng | D-A đã cấp (M4 đóng theo OD-M4-05, gồm duyệt GAP OD-M4-04 cho S38) — tiền đề bắt buộc trước pilot GO theo `sprint-38.md:7` + `sprint-39.md:7`, kể cả khi pilot không claim ô M4 nào; D-B đã chạy và hồ sơ rehearsal được owners xem xét (đặc biệt nếu dùng đường restore (b) hoặc claim F08/F09/F12 ở pilot); B-01..B-08 đã mở cho phạm vi pilot; điều kiện dừng/mở lại và authority đã ký (B-08); disposition B-10/B-11/B-12 cho đúng ô pilot claim | T03 live thu outcome/audit/phản hồi/sự cố thật; sự cố đi theo halt + OD-M5-03 disposition sau phiên | Pilot giữ NO-GO; dossier này + prep là trạng thái cuối cho tới quyết định mới — giữ nguyên, không tự hết hiệu lực và không tự mở |
| D-D | **GO phiên DX ở mức sandbox**: chỉ định developer độc lập theo OD-M5-01 và phê duyệt sandbox cho một phiên dùng gói T04 | Owner chỉ định developer (OD-M5-01); phê duyệt sandbox theo OD-M5-01/02 ở mức sandbox | DX-1..DX-6 thỏa: developer độc lập + tuyên bố độc lập; sandbox đúng bounds §4 của T04; host/observer tách riêng; danh mục trường evidence đã duyệt; tuyên bố tiền đề claim (DX-5); xác nhận halt ba vai | Một phiên DX thật tạo dữ liệu DX đầu tiên cho F12 ở mức sandbox | DX giữ ở mức đề bài; không claim trải nghiệm developer ngoài nhóm |
| D-E | **Dừng/hoãn**: giữ NO-GO, đóng băng prep, chưa cấp D-B/D-C/D-D | Owners nêu trên (khi một owner có thẩm quyền ghi nhận hoãn) | Không | Không mở khoá BLOCKER nào; mọi claim pilot giữ chưa chứng minh; prep vẫn truy được để mở lại khi owner quyết định khác | — (lựa chọn mặc định hiện tại) |

Ghi chú bàn giao:

- Thứ tự phụ thuộc: D-A là tiền đề bắt buộc trước D-C (pilot GO) — D-A có thể xét trước mọi quyết định pilot, nhưng D-C không được cấp khi M4 chưa đóng (kể cả phạm vi pilot không claim ô M4 nào); D-B trước D-C (rehearsal là cửa an toàn của pilot và tách khỏi GO theo OD-M5-02); D-B (rehearsal, OD-M5-02) và D-D (DX sandbox, OD-M5-01/02 ở mức sandbox) là quyền riêng, được xét/cấp tách với D-C theo điều kiện riêng của chúng, nhưng không thay thế D-A và không tự mở pilot.
- OD-M5-03 disposition sau live: khi đã có rehearsal/phiên pilot/DX thật, owners xác nhận disposition sự cố, kết quả và giới hạn của từng phiên trước khi trình bày kết quả pilot; pilot GO (nếu được cấp ở D-C) không phải release GO hoặc production GO.
- Mọi quyết định cấp quyền cần kèm: phạm vi, cửa sổ, vai được cấp bằng tên, đường rollback nếu là rehearsal, và điều kiện dừng/mở lại đã ký. Quyết định ngoài repo phải được ghi vào repo/plan mới có hiệu lực truy vết cho các assignment live tiếp theo.

## 8. Kiểm chứng của chính dossier

Dossier được lập bằng đọc trực tiếp artifact đã đóng băng, không chạy lại vector S38, không bật môi trường/quyền/người thật nào:

- Đối chiếu bốn đầu ra prep và bốn review R1 (đều PASS vòng 1) theo path ở §2; commit tương ứng `c161c47`, `27bd809`, `38b929a`, `5e8a656`.
- Đếm lại trên chính các artifact prep bằng script chỉ đọc trước khi chốt dossier: số dòng của file T01–T04, số nhãn `PREREQ-LIVE`/`PREREQ GO OD-M5-02`/`PREREQ-DX`, và sự hiện diện đủ mã B-01..B-12, E-1..E-12, C-1..C-14, H-1..H-10, O-1..O-12, CL-1..CL-14, I-1..I-10, DX-1..DX-6, D-01..D-16 — kết quả đếm ghi trong record `S39-T05-A1.md`.
- `git rev-parse HEAD` tại lúc lập hồ sơ là `5e8a65671ee7e8cff333e67cf6d157d7be45cc93` — đúng base được giao; thay đổi có sẵn ngoài phạm vi (`.gitignore`, `docs/PLAN.md`, sprint-36..40) không bị chạm tới.
- Nguồn chính: `docs/sprint-plans/sprint-39.md:7,11,13,21-31`; `docs/sprint-plans/sprint-38.md:7,33-34`; dossier S38 §5–§6 (gồm GAP OD-M4-04); bốn dossier/procedure/kit/package T01–T04 cùng record và review của chúng.
- Giới hạn: "chưa chỉ định/chưa ký/chưa chạy" kết luận theo nguồn trong repo tại base; quyết định ngoài repo phải được ghi vào repo/plan mới truy được trước khi mở khoá BLOCKER tương ứng.

## 9. Ranh giới không làm trong T05

- Không live/rehearsal/pilot/DX thật, không tạo fixture/dữ liệu/credential thật, không bật môi trường, không liên hệ đối tác hay người tham gia.
- Không quyết thay owner ở D-A..D-E, không tự đóng M4 (OD-M4-05), không tự duyệt GAP OD-M4-04, không tự cấp quyền rehearsal hay GO pilot/DX.
- Không nâng F09 partial thành đầy đủ, không suy diễn PASS cho X-01/traverse, không đặt gate số, không điền tên người/tổ chức vào ô BLOCKER.
- Không làm S40, không mở rộng phạm vi claim M3/M4 ngoài bốn claim F13/F08/F09/F12 đã truy vết ở S38.
