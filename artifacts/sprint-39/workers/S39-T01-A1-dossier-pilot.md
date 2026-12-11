# Hồ sơ mở pilot — Chuẩn bị NO-GO: ma trận claim M3/M4, profile exact, vai trò/quyền/dữ liệu, dừng/mở lại (Sprint 39)

- **Task / attempt / agent:** S39-T01 / S39-T01-A1 / `S39T01Dossier` (`silver-task`, route L+R)
- **Criterion reference:** `docs/sprint-plans/sprint-39.md` T01 (`:21`) + OD-M5-01/02 (`:29-30`) + dossier S38 (`artifacts/sprint-38/workers/S38-T07-A1-dossier-M4.md`, gồm GAP OD-M4-04 ở T08 và evidence bổ sung T09)
- **Base:** `f46256a839cab38a2b5f9e6359b9a0b1502122c1` (`f46256a`, S38-T09)
- **Phạm vi hồ sơ:** chỉ chuẩn bị phần không cần quyền truy cập pilot. Không bật môi trường thực địa, không cấp quyền thật, không chạy pilot, không liên hệ đối tác, không rehearsal/containment (T02), không thu evidence thực địa (T03), không DX test (T04).

## Verdict hồ sơ: NO-GO (chỉ chuẩn bị)

**Chưa mở pilot được.** Mọi ô cần quyết định OD-M5-01/02 đều là **BLOCKER** (§6): đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call, người tham gia thật, developer độc lập, môi trường và quyền pilot, điều kiện dừng/mở lại và quyết định GO đều **chưa được chỉ định/phê duyệt trong nguồn đã đọc** — hồ sơ không tự điền tên, không tự cấp quyền, không suy diễn GO. Thiếu quyền hoặc người tham gia thì vẫn NO-GO; không thay bằng drill lab, vai synthetic hay owner dự án tự chạy test (`docs/sprint-plans/sprint-39.md:11`).

Một tiền đề nữa chưa truy được là đã đóng: sprint-39 ghi phụ thuộc "S38 đã duyệt" (`docs/sprint-plans/sprint-39.md:7`), nhưng nguồn S38 tại base vẫn ghi **M4 MỞ — chờ owner duyệt riêng theo OD-M4-05** (`docs/sprint-plans/sprint-38.md:7`), kèm GAP provenance OD-M4-04 cho phạm vi S38 (T08) và sáu điều kiện owner chưa chốt của dossier §6. Hồ sơ này giữ nguyên trạng thái đó làm BLOCKER B-09, không tự nâng M4 thành đã duyệt.

## 1. Nguồn ràng buộc

- **OD-M5-01** (`docs/sprint-plans/sprint-39.md:29`): owner chỉ định đối tác, sponsor nghiệp vụ, owner dữ liệu, operator/on-call và developer độc lập; chốt use case, người tham gia, workload và cách giảm lộ/lưu evidence. Chưa có người hoặc tư cách đại diện thì không mở pilot.
- **OD-M5-02** (`docs/sprint-plans/sprint-39.md:30`): owner nghiệp vụ/dữ liệu/vận hành phê duyệt môi trường, quyền và điều kiện dừng/mở lại. Tách quyền rehearsal khỏi quyết định GO pilot; sự cố/quyền mất thì dừng, chỉ mở lại khi người có thẩm quyền chấp thuận.
- **OD-M5-03** (`docs/sprint-plans/sprint-39.md:31`): các owner xác nhận disposition sự cố, kết quả và giới hạn sau pilot; pilot GO không phải release GO hoặc production GO. Đây là đầu ra của T05, không phải quyết định của T01.
- **Yêu cầu roadmap** (`docs/sprint-plans/sprint-39.md:11`): đối tác và người tham gia thật ký phạm vi, quyền, trách nhiệm, thời gian/điều kiện dừng và mở lại; dùng môi trường/dữ liệu/workload được phép; job kỹ thuật không tương tác, người thật chỉ làm nghiệp vụ, vận hành, phản hồi và phê duyệt thật; developer ngoài nhóm tác giả thêm/sửa nghiệp vụ từ tài liệu và kiểm triển khai/nâng cấp an toàn; chỉ đóng khi owner liên quan ký kết quả.
- **Đề xuất chờ duyệt** (`docs/sprint-plans/sprint-39.md:13`): pilot giới hạn theo workload/tổ chức đã chọn, quyền ngắn hạn, bật từng phạm vi có kiểm soát. Không lấy số thời gian, lưu lượng, retention, capacity, SLO/RPO/RTO làm gate khi chưa có điều kiện đo và owner duyệt — hồ sơ này không đặt gate số nào.

## 2. Profile exact làm điểm xuất phát (lab S38, không phải pilot profile)

Giá trị dưới đây là profile S38 đã pin/admit ở T01 và đối chiếu lại ở T09 — điểm xuất phát để đối chiếu khi pilot profile được owner lập, **không** tự động là profile pilot:

| Thành phần | Giá trị exact (S38) | Nguồn |
| --- | --- | --- |
| Revision candidate | `bff84cb2ed57faed58d69b3088188b8da1257adc` | Manifest T01; dossier S38 §1 |
| Root wheel digest | `sha256:7abd4b882378b2deba097b295e8122708a23b108d69fee91fe14497e57c07517` (2 lượt build offline khớp; T09 rehash độc lập khớp) | Manifest T01; `S38-T09-A1.md` |
| Closure 5 wheel | `codology 0.1.0`, `argon2-cffi 25.1.0`, `argon2-cffi-bindings 26.2.0`, `cffi 2.1.1`, `pycparser 3.12` | Manifest T01 `wheels` |
| Contract / definitions | `m4-consumer/1.0.0`; `procurement.purchase_order 1.0.0`, `procurement.approve_purchase_order 2.0.0`, `procurement.finance_projection 1.0.0`, `finance.budget 1.0.0`, `finance.reserve_budget 1.0.0` | Manifest T01 `profile` |
| Paired graph | `declarations.py` pin `2.0.0`, newer-default `2.1.0`/`1.1.0`, role `paired_graph` (một file graph, không phải wheel thứ hai) | Manifest T01; dossier S38 §1 |
| Staged consumer/graph/schema/fixture | 12 file, 12 role digest (`app`, `automation`, `ai`, `graph`, `paired_graph`, `schema`, `fixture`, `function_graph`, `observer`, `durable_runtime`, `example_consumer`, `runtime_wiring`) | Manifest T01 `app_files`/`roles` |
| Runtime lab | `omp/19.4.11` observed = launcher pin; Python `3.13.17`, SQLite `3.50.4`, Windows | Manifest T01 `runtime` |
| Bản cài ngoài checkout (T09) | Wheel pin cài vào thư mục ngoài checkout; probe `-I` và tiến trình A (tạo pending rồi thoát hẳn) lẫn B (mới, resolve+replay cùng execution, đúng 1 ledger row) đều import từ site-packages của bản cài; teardown removed | `S38-T09-A1.md`; `S38-T09-A1-outside.json` (20 PASS + 1 NOT_CHECKED) |

Ranh giới của bảng trên:

- Fixture procurement (`120000`, PO/budget) là dữ liệu lab tổng hợp. Hồ sơ không trình bày nó là workload pilot, không đề xuất dùng làm dữ liệu pilot.
- Pilot profile phải được lập và duyệt riêng sau OD-M5-01/02, gồm các ô tương ứng: candidate revision/wheel digest sẽ cài tại đối tác, closure, app/automation/AI config, graph/schema, runtime tại môi trường pilot, workload và fixture/dữ liệu được phép. Ô nào của pilot profile chưa có giá trị thì ghi BLOCKER (§6), không mượn giá trị lab.
- Theo nguyên tắc OD-M4-04 (`docs/sprint-plans/sprint-38.md:33`): candidate, app, policy, graph hoặc layout đổi thì chạy bù đúng ô chịu tác động. Áp cho pilot: đổi profile thì claim tương ứng mất hiệu lực cho đến khi chạy bù trong môi trường đã duyệt.
- Evidence/vector S38 dùng để truy vết claim (T02 PASS `12 + 1 NOT_CHECKED`, T03 `46 + 1`, T04 `26 + 1`, T05 `21 + 1`, T06 `23 + 1`, T09 `20 + 1`; đếm lại từ JSON tại hồ sơ này, §8) là bằng chứng lab có biên, không thay thế bằng chứng thực địa có người và môi trường thật (roadmap `:11` cấm thay thế này).

## 3. Ma trận M3/M4 → claim pilot tương ứng

Phạm vi truy vết: dossier S38 §3 chỉ thiết lập bốn claim F13/F08/F09/F12 trên profile S38. Hồ sơ này ánh xạ đúng bốn claim đó; claim M3/M4 khác nếu pilot muốn dựa vào thì owner phải liệt kê và đối chiếu riêng — hồ sơ không tự mở rộng (BLOCKER B-09/B-10 cho các ô chưa chốt). Cột "claim pilot" là mệnh đề **sẽ phải chứng minh trong T03/T04 bằng người và môi trường thật**, không phải kết luận đã đạt.

| Claim | Đã thiết lập ở lab S38 (bounded) | Giới hạn giữ nguyên | Claim pilot tương ứng (chưa chứng minh) | Điều kiện cần để claim pilot có hiệu lực |
| --- | --- | --- | --- | --- |
| **F13** — business contract dùng chung app, automation, người, AI (`docs/product-readiness.md:31`) | T03: 3 consumer (app/job/AI) cùng contract `m4-consumer/1.0.0` và pin `procurement.approve_purchase_order 2.0.0`; discover → read/resolve → Function → validate → invoke pending → approver riêng decide → COMMITTED → replay/reconcile; AI live turn thật theo đúng chuỗi governed host tool, thiếu prerequisite thì BLOCKED không mock. T09 bổ sung: pending bền qua thoát tiến trình A, tiến trình B ngoài checkout resolve+replay cùng execution, đúng 1 commit | "Người" mới là principal approver trong lab, không phải người dùng/phê duyệt thật; AI resume do host dispatch dưới cùng principal, không claim model tự resume; traverse vắng theo contract §6.4 (hành trình pin không khai Link); T03 host parent cùng tiến trình (T09 chỉ đóng ô hai tiến trình cho đường budget) | Cùng một business contract (phiên bản pilot đã pin) được app/automation/AI của đối tác và người thật dùng trong workflow pilot đã duyệt, với phê duyệt thật của người có thẩm quyền | OD-M5-01 chốt use case/workload và người tham gia thật (BLOCKER B-01/B-05); OD-M5-02 duyệt môi trường + pilot profile + admission trên môi trường đó (B-06/B-07); người phê duyệt thật tách riêng khỏi người khởi tạo (mẫu lab `approver-reviewer`, §4) |
| **F08** — governance là đặc tính của engine (`docs/product-readiness.md:26`) | T04: 26 PASS gồm 16 deny vector — cross-tenant hai chiều, revoke-live giữa các bước và ngay tại cổng ghi, handle/locator giả mạo, payload/tool sai, decide sai hình dạng/hết hạn — đều deny không mutation, không lộ nội dung; T02: thiếu credential/omp thì BLOCKED | **X-01 KO-ACL `NOT_CHECKED` ở mọi lane T02–T06 và T09** (carve-out OD-M4-03, `ko_acl` trong mọi report PASS); C-03 structural (không có PID-separated file-open trace); host parent cùng tiến trình ở T03–T06; không có lượt tấn công live bằng model trong T04; redaction chỉ quan sát ở mức refusal đồng nhất, không suy ra threat model đầy đủ | Trên môi trường pilot, quyền đọc/invoke, ranh giới tenant và thu hồi quyền có hiệu lực sống với identity thật của đối tác; consumer không mở trực tiếp DB/authority ngoài đường governed | OD-M5-02 duyệt mô hình identity/tenant/grants ngắn hạn và thủ tục revoke tại đối tác (B-06/B-07); quyết định X-01 cho môi trường pilot: kiểm chứng ACL/PID-separated thật hay chấp nhận residual risk có ký (B-11); identity của host thật (không phải fixture `provision_subjects` của lab) |
| **F09** — audit và provenance (`docs/product-readiness.md:27`) | **Partial:** observer độc lập read-only đối chiếu ledger/decision/outbox và bất biến của state dưới deny/replay/upgrade ở mọi lane; quyết định tạo đúng 1 decision, deny không tạo decision/mutation | Chưa thiết lập audit mọi cửa/attempt (read deny, invoke deny, decide deny), schema+correlation actor–tenant–revision–outcome như audit trail, retention/redaction/export, tamper-evidence, provenance giải thích quyết định. Bằng chứng audit thuộc profile khác không được nhập khấu (OD-M4-05) | Evidence pilot đủ để owner đối chiếu outcome, sự cố và giới hạn sau pilot (phục vụ T05/OD-M5-03), với dữ liệu đã giảm lộ và được owner dữ liệu cho phép lưu | Owner dữ liệu chốt phạm vi audit tối thiểu cho pilot, các trường evidence được lưu, retention/export/xóa (B-03/B-10); nếu pilot đòi audit mọi cửa thì phải có vector/evidence riêng trên pilot profile, không suy ra từ ledger lab |
| **F12** — sửa nghiệp vụ một lần, công bố thay đổi an toàn (`docs/product-readiness.md:30`) | T06: lineage additive/default-only thật trên candidate đã pin — pending pin `2.0.0` sống qua migration, commit đúng 1 lần; 2 đổi breaking mẫu (definition-version, codec) bị chặn tại preflight; default serving không restore DB cũ | Breaking coverage chỉ 2 mẫu; bước host DDL normalization là chuẩn bị tường minh ngoài lineage; không claim reverse migration, wheel-pair, PostgreSQL compatibility hay support matrix | Chỉ khi pilot được duyệt gồm một thay đổi/upgrade trong phạm vi: thay đổi đó đi qua preflight/gate trên môi trường pilot và pending sống giữ pin; phần này thuộc kiểm T04, không thuộc T01 | OD-M5-02 duyệt có/không có vector upgrade trong pilot, ai thực hiện, rollback point do operator nào giữ (B-06/B-07); developer độc lập thực hiện từ tài liệu là nội dung T04. Nếu pilot đóng băng phiên bản thì F12 là **ngoài phạm vi claim pilot**, phải ghi tường minh như vậy thay vì ngụ ý |

Các ô ngang còn lại của acceptance S38 (dossier §4) ánh xạ sang pilot như sau:

- **Provision/thu hồi identity, tenant, fixture bằng runner không tương tác:** mẫu lab dùng credential qua biến môi trường, chỉ ghi fingerprint, teardown removed. Trong pilot, job kỹ thuật vẫn không tương tác và người thật không làm thay bước kỹ thuật (roadmap `:11`); cơ chế cấp identity thật là quyết định OD-M5-02 — **BLOCKER B-07**.
- **Read/resolve:** có bằng chứng lab; **traverse:** chưa chạy trên candidate đã pin — pilot journey có dùng traversal hay không phải do OD-M5-01 chốt; nếu có thì là ô phải kiểm riêng (**BLOCKER B-12**), nếu không thì ghi waive tường minh theo contract §6.4.
- **Durable locator + fresh session/resume:** T05 chứng minh ở tầng session; T09 chứng minh hai tiến trình ngoài checkout cho đường budget. Claim pilot chỉ mở rộng được tới đúng đường workflow pilot đã duyệt và đã chạy bù trên pilot profile.
- **Không log credential/locator thô/payload nhạy cảm:** mẫu giảm lộ của lab (fingerprint, env allowlist, không secret marker trong report) là tiền lệ thiết kế để đề xuất trong §4, nhưng danh mục trường được phép lưu trong pilot do owner dữ liệu duyệt — **BLOCKER B-03**.

## 4. Vai trò, quyền và dữ liệu dự kiến (dự thảo để owner điền, chưa có hiệu lực)

Bảng này chỉ phân định **vai** và quyền tối thiểu dự kiến theo mẫu lab + OD-M5-01/02. Mọi ô người/tổ chức đều trống chờ chỉ định; hồ sơ không gán tên. Quyền trong bảng là quyền *dự kiến xin duyệt*, chưa được cấp và chưa được bật.

| Vai (theo OD-M5-01/02 + roadmap) | Trách nhiệm dự kiến | Quyền dự kiến (ngắn hạn, tối thiểu) | Dữ liệu dự kiến tiếp cận | Trạng thái |
| --- | --- | --- | --- | --- |
| Đối tác (tổ chức chủ trì pilot) | Cung cấp môi trường, người tham gia, workload thật trong phạm vi đã ký | Quyết định trong phạm vi tổ chức mình theo OD-M5-01/02 | Dữ liệu nghiệp vụ thuộc phạm vi đã duyệt | **BLOCKER B-01** — chưa chỉ định |
| Sponsor nghiệp vụ | Ký phạm vi, use case, outcome mong đợi; nhận disposition sau pilot (OD-M5-03 phía T05) | Phê duyệt phạm vi nghiệp vụ; không tự cấp quyền kỹ thuật | Kết quả/outcome đã giảm lộ | **BLOCKER B-02** — chưa chỉ định |
| Owner dữ liệu | Chốt loại dữ liệu, cách giảm lộ, lưu/retention/export/xóa evidence | Duyệt (hoặc từ chối) từng loại dữ liệu và trường evidence | Quyết định trên danh mục dữ liệu, không tiếp cận thừa | **BLOCKER B-03** — chưa chỉ định |
| Operator / on-call đại diện | Vô hiệu hoá tiếp nhận, cô lập, rollback/restore khi diễn tập và khi có sự cố (T02/T03); trực trong cửa sổ pilot | Quyền dừng trong phạm vi đã duyệt; quyền mở lại chỉ theo §5 sau phê duyệt lại | State vận hành tối thiểu cần để containment/reconcile | **BLOCKER B-04** — chưa chỉ định |
| Người có thẩm quyền dừng/mở lại | Ra quyết định mở lại sau sự cố theo OD-M5-02; có thể là một trong các owner trên nhưng phải được nêu tên riêng | Mở lại pilot sau khi §5 thỏa; không mở lại thay owner khác ngoài thẩm quyền của mình | Báo cáo sự cố, trạng thái dữ liệu/audit đã kiểm | **BLOCKER B-04/B-08** — chưa chỉ định |
| Người dùng thật của đối tác | Chạy workflow nghiệp vụ thật trong scope; phản hồi | Chỉ nghiệp vụ trong scope; không thao tác kỹ thuật thay job/runner | Dữ liệu nghiệp vụ thuộc vai của họ | **BLOCKER B-05** — chưa có người/tư cách |
| Người phê duyệt nghiệp vụ thật | Decide các invoke chờ phê duyệt; tách riêng khỏi người khởi tạo (mẫu lab: approver principal riêng ở T03/T04) | Decide đúng các hành động được phân quyền; hết hạn/hình dạng sai bị deny | Nội dung tối thiểu cần để decide | **BLOCKER B-05** — chưa có người/tư cách |
| Developer độc lập (ngoài nhóm tác giả) | Thêm/sửa một luật nghiệp vụ từ tài liệu; kiểm deploy/upgrade an toàn (nội dung T04) | Chỉ trong phạm vi được phép của T04; không đổi dữ liệu pilot ngoài phê duyệt | Tài liệu + môi trường/phạm vi T04 đã duyệt | **BLOCKER B-05** — chưa chỉ định (phục vụ T04) |
| AI principal (nếu pilot gồm AI) | Tiêu thụ cùng contract qua governed toolset, scope hẹp, bị deny/approval như người (mẫu F13 lab) | Không vượt grant của phiên; không tự resume sau decision nếu không được thiết kế/duyệt riêng | Chỉ qua governed read/resolve trong grant | **BLOCKER B-07** — có/không dùng AI trong pilot chưa quyết |
| Người giữ evidence / lập dossier T05 | Đối chiếu phạm vi, evidence, phản hồi, sự cố còn mở trước OD-M5-03 | Đọc evidence đã giảm lộ trong phạm vi owner dữ liệu cho phép | Evidence theo danh mục B-03 | **BLOCKER B-03/B-10** — chưa chỉ định |

Nguyên tắc phân quyền dự kiến (đề xuất, chờ duyệt ở OD-M5-02):

- Người khởi tạo invoke và người phê duyệt phải là principal khác nhau; quyết định hết hạn hoặc sai hình dạng không tạo mutation (mẫu T04).
- Quyền rehearsal (T02) tách khỏi quyết định GO pilot (T03): duyệt rehearsal không hàm ý duyệt GO và ngược lại.
- Quyền ngắn hạn theo từng phạm vi bật có kiểm soát (`docs/sprint-plans/sprint-39.md:13`); hết phạm vi/hết cửa sổ thì quyền hết hiệu lực, không tự gia hạn.
- Credential/secret do môi trường pilot quản lý, truyền qua kênh mà owner vận hành duyệt; evidence chỉ chứa fingerprint/dạng đã giảm lộ, không chứa giá trị thô (mẫu lab T02/T09) — cơ chế cụ thể là **BLOCKER B-07**.
- Job kỹ thuật (provision/runner/observer) không tương tác với người; người thật chỉ làm nghiệp vụ, vận hành, phản hồi, phê duyệt thật (roadmap `:11`).

## 5. Điều kiện dừng và mở lại (dự thảo trên nguồn, hiệu lực sau OD-M5-02)

Nội dung dưới đây soạn từ OD-M5-02, roadmap acceptance và mô tả T02 của sprint-39 để owner duyệt. **Chưa có hiệu lực** cho tới khi owner nghiệp vụ/dữ liệu/vận hành ký (B-08). Hồ sơ không đặt ngưỡng số (thời gian, lưu lượng, tỉ lệ lỗi) vì chưa có điều kiện đo và owner chưa duyệt (`docs/sprint-plans/sprint-39.md:13`).

Dừng pilot (dự thảo trigger):

- xảy ra sự cố thuộc phạm vi pilot, lộ dữ liệu, hoặc quyền bị mất/thu hồi — OD-M5-02: "sự cố/quyền mất thì dừng".
- quan sát thấy deny/revoke không có hiệu lực, rò rỉ xuyên tenant, commit trùng (double-commit), hoặc state/audit không còn đối chiếu được bằng observer độc lập.
- profile vận hành lệch khỏi pilot profile đã pin (candidate/app/policy/graph/layout đổi) mà chưa chạy bù ô chịu tác động.
- workload hoặc dữ liệu vượt phạm vi/đối tác/thời gian đã ký; hoặc không còn người tham gia/on-call có mặt trong cửa sổ đã duyệt.

Khi dừng:

- dừng tiếp nhận workflow mới trong phạm vi bị ảnh hưởng; giữ nguyên pending và pin phiên bản, không tự chạy lại nghiệp vụ.
- reconcile các execution ở trạng thái chưa rõ (tinh thần `UNKNOWN` của T02 trong `docs/sprint-plans/sprint-39.md:22`) thay vì suy đoán kết quả.
- bảo toàn dữ liệu/audit để kiểm tra; containment/rollback/restore chỉ thực hiện trong diễn tập T02 đã có evidence hoặc theo lệnh của operator/on-call có thẩm quyền trong pilot thật (T03).

Mở lại (tất cả phải thỏa, theo OD-M5-02):

- nguyên nhân được disposition bởi owner có thẩm quyền (ở giai đoạn pilot, disposition cuối cho T05 thuộc OD-M5-03).
- containment đã chứng minh/kiểm chứng còn đúng: dữ liệu và audit được kiểm trước khi mở lại (mô tả T02, `docs/sprint-plans/sprint-39.md:22`).
- người có thẩm quyền dừng/mở lại chấp thuận mở lại tường minh; không tự mở lại khi chạm điều kiện dừng (T03: "không tự mở lại", `docs/sprint-plans/sprint-39.md:23`).
- nếu candidate/profile đã đổi trong lúc dừng: re-pin pilot profile và chạy bù đúng ô chịu tác động trước khi mở lại.
- cửa sổ thời gian, người trực và quyền ngắn hạn được làm mới nếu đã hết hạn.

## 6. Sổ BLOCKER (mọi ô thiếu đều dừng tại đây)

| ID | BLOCKER | Hệ quả | Mở khoá bằng | Chặn task |
| --- | --- | --- | --- | --- |
| B-01 | **Đối tác và use case/workload chưa chỉ định** (OD-M5-01) | Không lập được pilot profile khớp, không biết claim nào pilot cần | Owner chỉ định đối tác, use case, workload, cách giảm lộ/lưu evidence | T02–T04 |
| B-02 | **Sponsor nghiệp vụ chưa chỉ định/ký phạm vi** (OD-M5-01) | Không có người ký outcome và phạm vi nghiệp vụ | Chỉ định sponsor và ghi nhận ký phạm vi | T03, T05 |
| B-03 | **Owner dữ liệu chưa chỉ định**; danh mục dữ liệu, giảm lộ, retention/export/xóa chưa chốt (OD-M5-01) | Không biết dữ liệu và trường evidence nào được dùng/lưu | Chỉ định owner dữ liệu và duyệt danh mục dữ liệu + evidence | T02–T05 |
| B-04 | **Operator/on-call và người có thẩm quyền dừng/mở lại chưa chỉ định** (OD-M5-01/02) | Không ai thực thi containment hợp lệ, không ai mở lại hợp lệ | Chỉ định operator/on-call và authority dừng/mở lại bằng tên/vai | T02, T03 |
| B-05 | **Người tham gia thật chưa có**: người dùng, người phê duyệt thật, developer độc lập (T04); tư cách đại diện chưa xác lập (OD-M5-01) | Không có workflow/phê duyệt/DX test thật; synthetic không thay thế được | Chỉ định người thật và vai đại diện của từng người | T03, T04 |
| B-06 | **Môi trường pilot chưa phê duyệt** (OD-M5-02): host, OS/runtime tại đối tác, identity mapping, mạng/kết nối | Giá trị runtime lab không tự áp; không admission được trên môi trường pilot | Owner vận hành/duyệt môi trường và lập pilot profile exact tại đó | T02–T04 |
| B-07 | **Quyền pilot chưa cấp/duyệt**: grants ngắn hạn, credential/secret handling, AI principal nếu có, tách quyền rehearsal khỏi GO (OD-M5-02) | Không được bật bất kỳ phạm vi thật nào | Duyệt ma trận quyền §4 và cấp quyền theo cửa sổ đã ký | T02–T04 |
| B-08 | **Điều kiện dừng/mở lại và cửa sổ thời gian chưa ký** (OD-M5-02); §5 mới là dự thảo | Không có căn cứ dừng/mở lại hợp lệ, không có ngưỡng đã duyệt | Owners ký điều kiện dừng/mở lại, cửa sổ, authority mở lại | T02, T03 |
| B-09 | **Tiền đề S38 chưa truy được là đã đóng**: M4 MỞ chờ OD-M4-05, GAP OD-M4-04 cho S38, 6 điều kiện dossier §6 chưa có ghi nhận duyệt trong nguồn đã đọc | Không được trình bày claim M3/M4 như đã được owner duyệt cho pilot | Owner quyết riêng theo OD-M4-05 và duyệt GAP OD-M4-04 (hoặc waive/chỉ định chạy bù từng ô: X-01, traverse, F09 scope, residuals R2–R7, revision-set thay wheel-pair) | Dùng claim cho pilot (T02–T04) |
| B-10 | **Phạm vi F09 audit cho pilot chưa chốt**: audit mọi cửa/attempt, correlation, export/retention/tamper-evidence | Evidence pilot có thể thiếu cho T05/OD-M5-03 dù ledger khớp | Owner dữ liệu/vận hành chốt phạm vi audit tối thiểu; thiếu thì là vector phải làm riêng trên pilot profile | T03, T05 |
| B-11 | **X-01 KO-ACL trên môi trường pilot chưa kiểm** (`NOT_CHECKED` mọi lane S38+T09) | Không claim được consumer cùng SID bị chặn mở trực tiếp DB/authority tại pilot | Kiểm chứng ACL/PID-separated trên pilot host, hoặc owner ký chấp nhận residual risk cho pilot | T03 (claim F08 pilot) |
| B-12 | **Traverse chưa chạy trên candidate đã pin** | Nếu journey pilot dùng traversal thì read/resolve evidence không đủ | Chốt journey có/không dùng traverse; nếu có, chạy bù trên pilot profile; nếu không, waive tường minh | T03 (claim F13 pilot) |

## 7. Trình tự mở pilot (GO) sau hồ sơ này

Các bước dưới đây là thứ tự suy ra từ sprint-39; hồ sơ T01 chỉ hoàn thành bước chuẩn bị trên giấy. Chưa bước nào được thực thi trong T01:

1. Owner quyết M4 riêng theo OD-M4-05 và duyệt GAP OD-M4-04 cho S38 (mở B-09), hoặc chỉ định rõ ô nào waive/ô nào chạy bù.
2. OD-M5-01: chỉ định đối tác, sponsor, owner dữ liệu, operator/on-call, developer độc lập; chốt use case, người tham gia, workload, giảm lộ/lưu evidence (mở B-01..B-05).
3. OD-M5-02: phê duyệt môi trường, quyền ngắn hạn (tách rehearsal khỏi GO), điều kiện dừng/mở lại và cửa sổ pilot; lập pilot profile exact và admission trên môi trường pilot (mở B-06..B-08, B-10..B-12 tùy quyết định).
4. T02 (route F, quyền rehearsal riêng): operator đại diện diễn tập containment — dừng tiếp nhận, cô lập, rollback/restore; giữ pending/pin, reconcile chưa rõ, kiểm dữ liệu/audit trước mở lại.
5. Quyết định GO pilot riêng theo OD-M5-02 bởi authority đã nêu tên. Không có quyết định này thì T03 không bắt đầu.
6. T03: người thật chạy workflow trong scope đã duyệt; chạm điều kiện dừng thì halt, không tự mở lại.
7. T04: developer ngoài nhóm thêm/sửa nghiệp vụ từ tài liệu, kiểm deploy/upgrade an toàn trong phạm vi được phép.
8. T05 + OD-M5-03: owners xác nhận disposition sự cố, kết quả và giới hạn. Pilot GO (nếu có) không phải release GO hoặc production GO.

## 8. Kiểm chứng của chính hồ sơ và chỉ mục nguồn

Hồ sơ được lập bằng đọc trực tiếp artifact đã đóng băng, không chạy lại vector S38, không bật môi trường/quyền thật nào:

- Đếm lại từ JSON bằng script chỉ đọc (`json` + `collections.Counter`): admission T01 `12 PASS`; T02 PASS `12 PASS + 1 NOT_CHECKED`; T03 `46 + 1`; T04 `26 + 1`; T05 `21 + 1`; T06 `23 + 1`; T09 `20 + 1` — khớp dossier S38 §7 và các worker record. Vector `ko-acl-direct-file-access` là `NOT_CHECKED` (carve-out OD-M4-03) trong mọi report trên, gồm cả T09.
- `git rev-parse HEAD` tại lúc lập hồ sơ là `f46256a839cab38a2b5f9e6359b9a0b1502122c1` — đúng base được giao; thay đổi có sẵn ngoài phạm vi (`.gitignore`, `docs/PLAN.md`, các sprint plan) không bị chạm tới.
- Nguồn chính: `docs/sprint-plans/sprint-39.md:7,11,13,21-31`; `docs/sprint-plans/sprint-38.md:7,33-34`; `artifacts/sprint-38/workers/S38-T07-A1-dossier-M4.md` (§1–§8); `S38-T07-A1.md`, `S38-T08-A1.md`, `S38-T09-A1.md` (gồm raw các dòng bị cắt hiển thị); `S38-T01-A1-admission-manifest.json`; các report PASS T02–T06/T09; `docs/product-readiness.md:26-31` (định nghĩa F08/F09/F12/F13).
- Giới hạn: hồ sơ không có thông tin ngoài repo về đối tác/owner (không liên hệ ngoài theo phạm vi); "chưa chỉ định/chưa ký" là kết luận theo nguồn trong repo tại base, không khẳng định ngoài repo không tồn tại quyết định riêng — nếu owner có quyết định ngoài repo này thì cần ghi vào repo/plan để truy được trước khi mở khoá BLOCKER tương ứng.

## 9. Ranh giới không làm trong T01

- Không rehearsal/containment (T02), không chạy pilot hay thu evidence thực địa (T03), không DX test (T04), không lập T05 dossier.
- Không bật môi trường, không cấp quyền, không tạo identity/credential thật, không liên hệ đối tác hay người tham gia.
- Không đặt gate số (thời gian/lưu lượng/retention/capacity/SLO/RPO/RTO) và không tự điền tên người/tổ chức vào ô BLOCKER.
- Không tự quyết M4 (OD-M4-05), không tự duyệt GAP OD-M4-04, không nâng claim F09 partial lên PASS, không suy ra PASS cho X-01/traverse.
