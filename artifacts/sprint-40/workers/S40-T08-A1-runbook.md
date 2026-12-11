# S40-T08-A1 · Runbook vận hành (DRAFT — PREP ONLY, CHƯA GÁN OWNER)

**Trạng thái:** Runbook dự thảo để review độc lập (cycle S40-T08-C1). Tài liệu này **không thực thi**, không gán người thật, không dùng môi trường/dữ liệu thật, không tuyên bố profile nào được hỗ trợ, không cam kết SLO và không ký readiness. Mọi bước vận hành thật đều gắn nhãn `RB-PREREQ-*` ở §0: chỉ được dùng khi owner security và vận hành đã duyệt theo OD-M6-03 và các vai đã được gán tên thật. Chưa đủ một `RB-PREREQ` nào thì phần liên quan dừng ở `BLOCKED` — không diễn giải là PASS.

- **Task / attempt / agent:** S40-T08 / S40-T08-A1 / `S40T08Runbook` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T08-C1, rồi worker commit + push sau PASS; freeze scope từ `ready_for_review`). Vận hành/diễn tập live giữ route F khi có môi trường và owner được duyệt.
- **Base:** `3c79ea0774ac6e252c01d9f7bea69a5423231868`
- **Criterion reference:** `docs/sprint-plans/sprint-40.md` T08 (incident/triage, cấp quyền, halt, recovery, escalation; checklist ai-làm-gì và evidence trước khi mở lại) + S40-T05 register (SEC-01…SEC-15) + S40-T06 procedure (HALT-01…07, proof sau reopen) + S40-T07 procedure (RB-HALT-01…07, safe default rollback) + S39-T02 halt H-1…H-10 (kế thừa qua S39-T03 kit) + `docs/dev/recovery-runbook.md` + OD-M6-03 (chưa chốt)
- **Runbook nền:** `docs/dev/recovery-runbook.md` §1–§6 và bảng chủ sở hữu cuối trang (hiện ghi "Chưa gán" mọi dòng) — runbook này cụ thể hoá nó thành quy trình triage/escalation có checklist mở lại, không thay hướng dẫn DBA/operator của deployment thật và không tự điền người phụ trách.

## 0. Cổng trước khi dùng thật (RB-PREREQ) — điều kiện trước mọi thao tác thật

Không thao tác thật nào ở §2–§9 được chạy cho tới khi toàn bộ RB-PREREQ dưới đây đủ. Các mã này là mã riêng của runbook này; nội dung cổng tương ứng PREREQ-ENV-01…06 của S40-T06/S40-T07 nhưng cộng thêm yêu cầu điền bảng vai ở §1.

| Mã | Điều kiện | Bằng chứng tối thiểu trước khi dùng |
| --- | --- | --- |
| RB-PREREQ-01 | OD-M6-03 đã chốt: threat profile, tiêu chí xử lý finding SEC-01…SEC-15, recovery/retention, tiêu chí canary/halt/rollback, và người nhận on-call cho đúng môi trường sẽ dùng | Quyết định ghi trong ticket/plan đã duyệt: môi trường đích, profile, retention của backup/evidence/artifact, kênh thông báo và kênh escalation |
| RB-PREREQ-02 | Profile và candidate được pin lại tại thời điểm xử lý: hàng profile có lane trên exact candidate theo S40-T04 không còn `BLOCKED` cho lane dự định dùng, candidate build/admit theo S40-T03 (hiện chỉ các lane Windows/Python 3.13/SQLite có PASS local) | Manifest pin: revision + digest từng wheel + closure; hàng profile T04 không `BLOCKED`, hoặc lane riêng trên exact candidate đã tạo và review |
| RB-PREREQ-03 | Mọi vai ở §1 đã gán tên người/nhóm + người thay thế, quyền tối thiểu đã kiểm bằng thao tác thật | Bảng §1 đã điền (không còn `CHƯA GÁN`), quyền được kiểm và ghi; observer độc lập là người/kênh riêng với operator thực thi |
| RB-PREREQ-04 | Danh mục dữ liệu được chạm vào đã được owner dữ liệu duyệt tường minh từng trường; mặc định cấm credential/locator thô/raw payload nhạy cảm ngoài danh mục đó | Danh mục đã duyệt ghi trong ticket; fixture/lab chỉ dùng dữ liệu tổng hợp thuộc danh mục |
| RB-PREREQ-05 | Observer độc lập read-only dựng trước thao tác ghi đầu tiên và độc lập với đường ghi (kết nối/role riêng) | Observer xác nhận đọc được ledger/approval/audit/outbox/canary bằng kết nối riêng và không có quyền write |
| RB-PREREQ-06 | Nếu owner chọn ngưỡng số (SLO/RPO/RTO, thời hạn thông báo/phản hồi) thì phương pháp đo được duyệt trước theo yêu cầu sprint-40; runbook này không tự đặt ngưỡng số nào | Quyết định "không có ngưỡng số cho ca này" được ghi, hoặc phương pháp đo đã duyệt kèm ngưỡng |

## 1. Vai trò — mọi ô người phụ trách hiện là CHƯA GÁN

Bảng này cố ý không điền tên: điền người chỉ bằng quyết định OD-M6-03 (RB-PREREQ-01/03), không điền trong draft này. Một người có thể đảm nhiệm nhiều vai trò chỉ khi service owner ghi rõ phân tách/kiểm soát kép (đúng `docs/dev/recovery-runbook.md` mục Vai trò và quyền tối thiểu); observer và incident lead ký proof không được là người vừa thực thi thao tác đó.

| Vai | Người/nhóm + thay thế | Quyền tối thiểu | Kênh escalation/approval |
| --- | --- | --- | --- |
| Incident lead / on-call chính | **CHƯA GÁN** (chờ OD-M6-03) | Tuyên bố incident, duyệt phạm vi dừng, target restore, rollback/redrive và điều kiện mở lại; không tự vượt stop gate, không tự ký proof của ca mình duyệt | Toàn bộ escalation ở §8 kết thúc tại vai này |
| On-call thay thế | **CHƯA GÁN** (chờ OD-M6-03) | Thay incident lead khi chính vắng mặt; mất liên lạc cả hai là halt H-9 (§5) | Kế thừa kênh của incident lead |
| Service owner | **CHƯA GÁN** (chờ OD-M6-03) | Chịu trách nhiệm cuối cho mở lại dịch vụ và chấp nhận rủi ro còn lại bằng văn bản | Nhận bàn giao §9, xác nhận bằng văn bản |
| Host/DB operator | **CHƯA GÁN** (chờ OD-M6-03) | Dừng admission/worker/relay, backup/restore target cô lập, đổi default qua channel đã hỗ trợ; write chỉ trên target đã duyệt | Channel, DB, artifact |
| Framework operator / maintainer | **CHƯA GÁN** (chờ OD-M6-03) | Chỉ gọi workflow đã hỗ trợ (`resume`/`reconcile`/preview/authorize); không có quyền SQL sửa bảng internal | Ledger, pin, hành vi `UNKNOWN` |
| Consumer owner | **CHƯA GÁN** (chờ OD-M6-03) | Giữ request key/intent/reference gốc và hành vi replay ở phía consumer | Pause/replay phía consumer |
| Receiver owner | **CHƯA GÁN** (chờ OD-M6-03) | Kiểm receipt/effect từ store độc lập, xác nhận dedup/retention trước khi relay mở lại | Receipt, quarantine, retention |
| Security/credential owner | **CHƯA GÁN** (chờ OD-M6-03) | Cấp/thu hồi/rotate credential qua kênh secret đã duyệt; kiểm observer read-only và revoke cũ (§3) | Toàn bộ cấp quyền §3 |
| Independent observer/approver | **CHƯA GÁN** (chờ OD-M6-03) | Chỉ read-only; ký từng proof bằng quan sát độc lập của mình | Mốc sự thật khi các vai bất đồng (H-10) |

## 2. Severity và thông báo — DRAFT, không cam kết SLO

Severity dưới đây là phân loại draft theo **tác động quan sát được và khả năng chứa**, không theo nhãn finding. Runbook này **không đặt thời hạn phản hồi/xử lý, không đặt SLO/RPO/RTO và không hứa thời gian thông báo**: mọi con số như vậy chỉ có hiệu lực khi owner duyệt phương pháp đo kèm ngưỡng theo RB-PREREQ-06 (đúng đề xuất S40-T05 §6 và yêu cầu sprint-40). Cột thông báo là danh sách **vai** cần nhận tin theo draft này, không phải cam kết kênh hay thời hạn — kênh thật chờ RB-PREREQ-01. Chưa phân loại được thì xếp theo mức cao hơn và ghi rõ "chưa phân loại được", không hạ mức để né halt.

| Severity draft | Định nghĩa quan sát được | Ví dụ khớp halt ở §5 | Thông báo tới các vai (đều CHƯA GÁN) |
| --- | --- | --- | --- |
| SEV-1 | Lộ secret/dữ liệu ngoài danh mục, double-commit hoặc rò rỉ xuyên tenant/phạm vi, lịch sử bị viết lại, authority rollback không phát hiện được | H-4, H-7, HALT-07, RB-HALT-07 | Incident lead, security/credential owner, service owner; dừng lan truyền evidence thô trước khi thông báo tiếp |
| SEV-2 | Phải đóng admission/relay trên diện rộng vì `UNKNOWN` chưa kết luận, restore thiếu ledger/audit, pin/artifact sai digest, authority stale/mất liên lạc | H-3, H-5, H-8, H-9, HALT-02…06, RB-HALT-03…06 | Incident lead, các owner của boundary liên quan, observer |
| SEV-3 | Ảnh hưởng khoanh được trong một cohort/target: pending kẹt do pin/channel/mapping, canary chạy sai bản, credential của một vai không kiểm được thu hồi | H-2, H-6, RB-HALT-02, RB-HALT-04 | Incident lead và owner của cohort/boundary liên quan, observer |
| SEV-4 | Suy giảm có chứa được, state không mơ hồ, không cần halt toàn cục; vẫn ghi ticket và vẫn áp checklist mở lại ở §7 cho phần bị ảnh hưởng | Không halt nào ở §5, hoặc halt đã phân loại và đóng có evidence | Incident lead; các vai khác nhận theo bàn giao §9 |

Liên hệ với S40-T05: nhãn CRITICAL/HIGH/MEDIUM/LOW của finding (SEC-01…SEC-15) là mức rủi ro bảo mật của lỗ hổng để owner xử lý theo OD-M6-03, **không** tự động thành severity của incident đang chạy. Incident thật được xếp severity theo tác động quan sát được ở bảng trên; finding liên quan được trích mã SEC trong ticket khi có evidence nối kết, và finding nào cũng giữ nguyên trạng thái mở cho tới khi OD-M6-03 quyết xử lý-hoặc-chấp-nhận có thời hạn.

## 3. Incident và triage

Mỗi bước ghi run/incident ID, thời điểm UTC, vai thực hiện, candidate digest, DB/target, backup/restore reference và kết quả kiểm độc lập trong ticket đã duyệt. Chỉ ghi metadata không bí mật; không đính kèm DSN, passphrase, token, credential/hash, raw request hay payload nhạy cảm.

1. `RB-PREREQ-03` **Ghi nhận:** người phát hiện (vai bất kỳ) mở incident bằng quan sát thô nhất có được: thời điểm UTC, target/profile, candidate đang chạy nếu biết, dấu hiệu đã thấy. Chưa kết luận nguyên nhân ở bước này; thiếu RB-PREREQ-01/03 thì ghi `BLOCKED — CHƯA GÁN` và vẫn giữ nguyên trạng thái hệ thống, không tự vận hành.
2. `RB-PREREQ-03` **Incident lead tuyên bố phạm vi:** severity draft (§2), phần bị halt hay chỉ cohort bị đóng, điều kiện mở lại (§7) và đường xử lý dự kiến (§6). Tuyên bố ghi trong ticket trước thao tác ghi/sửa đầu tiên.
3. `RB-PREREQ-03` **Dừng ghi và relay** theo đúng thứ tự của S40-T06 §2 / recovery-runbook §1: dừng admission trước, sau đó consumer retry, host worker/launcher và relay; chờ worker hiện hành kết thúc hoặc được xác nhận đã dừng. Không kill tiến trình đang ở giữa giao dịch — nếu không tránh được thì trạng thái ghi `UNKNOWN` ngay từ đầu và xử lý ở bước 5, không xử lý như chưa xảy ra.
4. `RB-PREREQ-05` **Bảo toàn mốc độc lập:** observer chụp snapshot trước mọi sửa đổi (bảng nghiệp vụ kèm canary, ledger, approvals/decisions/audit, outbox, schema marker, receiver effect/receipt counts bằng store riêng) làm mốc đối chiếu cho mọi proof ở §7. Snapshot này là mốc sự thật khi các vai bất đồng (H-10).
5. `RB-PREREQ-05` **Phân loại halt và trạng thái mơ hồ:** đối chiếu §5; mọi `UNKNOWN`, receipt thiếu/khác intent/không tin cậy, mismatch snapshot giữ nguyên trạng thái đóng/quarantine. Reconcile chỉ bằng đường đọc được hỗ trợ trên request key gốc (§6); không retry mù, không mint key/ref mới, không sửa tay ledger/approval/outbox/pin/audit/receipt để "dọn" ca.
6. `RB-PREREQ-01` **Chọn đường xử lý:** incident lead tuyên bố một trong ba đường ở §6 (rollback app / restore dữ liệu / forward-fix sau duyệt) và ghi lý do. Chưa chọn được đường hoặc thiếu điều kiện tiên quyết của đường đã chọn thì giữ đóng và escalate theo §8, không thử đường khác ngầm.
7. `RB-PREREQ-01` **Thông báo:** theo severity ở §2 tới các vai liên quan qua kênh đã duyệt ở RB-PREREQ-01. Nội dung thông báo chỉ gồm ID, severity draft, phạm vi đã đóng, halt mã nào, đường đã chọn và điều kiện mở lại; không kèm dữ liệu nhạy cảm (§9).

Vai thực thi và vai xác minh tách nhau ở mọi bước trên: operator thực thi không tự ký proof của mình; observer ký bằng quan sát độc lập; incident lead duyệt mở lại nhưng không tự thay chữ ký observer.

## 4. Cấp quyền

Nguyên tắc lấy từ recovery-runbook §6 và S40-T06 §5.2: cấp quyền chỉ qua hệ thống quản lý được phê duyệt; credential mới được cấp không bao giờ thay thế việc kiểm chứng credential cũ đã bị từ chối; secret không xuất hiện trong ticket, terminal capture hay evidence; observer có write là halt, không phải tiện lợi được chấp nhận.

1. `RB-PREREQ-03` **Yêu cầu:** vai cần quyền ghi trong ticket: vai trò đích, phạm vi đúng target đã duyệt, thời hạn cần quyền, và thao tác cụ thể sẽ làm. Yêu cầu chung chung ("quyền admin để xử lý") không được duyệt.
2. `RB-PREREQ-01` **Phê duyệt:** security/credential owner duyệt về quyền và kênh secret; incident lead đồng ý về phạm vi ca. Restore, redrive, thay đổi authority (reset/disable/recover) và đổi default artifact cần thêm xác nhận của owner boundary tương ứng trong cùng ticket.
3. `RB-PREREQ-03` **Cấp:** host/DB operator hoặc security/credential owner cấp đúng quyền tối thiểu trên đúng target đã duyệt, qua env/kênh secret đã phê duyệt. Framework operator không nhận quyền SQL sửa bảng internal ở bất kỳ bước nào; observer chỉ nhận quyền read-only riêng.
4. `RB-PREREQ-03` **Kiểm bằng thao tác thật:** người cấp và observer cùng xác nhận: quyền mới thực thi được thao tác đã xin; observer bị từ chối khi thử ghi; credential cũ (nếu là rotate) bị từ chối trên đúng target. Thiếu một kiểm nào thì quyền đó coi như chưa sẵn sàng để dùng (§7 hàng quyền).
5. `RB-PREREQ-03` **Thu hồi/rotate/retire:** credential hết ca, hết hạn hoặc sau rotate phải được thu hồi và kiểm chứng từ chối được bằng thao tác thật; credential lab của lần chạy cũ bị từ chối trên target đích (mẫu S40-T06 ca D). Không kiểm được thu hồi là halt HALT-05/RB-HALT-05/H-2, giữ phần liên quan đóng.
6. `RB-PREREQ-05` **Authority riêng:** thao tác account host-local (reset/disable/recover) đi qua terminal trusted theo `docs/dev/host-operations.md`; restore authority luôn đi kèm `check-restore` với anchor nằm ngoài backup. Runbook này không chép lệnh hay secret thật vào ticket/evidence.

## 5. Halt — bảng nối ba hệ mã, dừng ngay và giữ đóng

Halt không phải lỗi của ca: mọi halt giữ admission/relay của phạm vi liên quan đóng, giữ nguyên state, ghi mã halt và lý do vào ticket, escalate theo §8. Chỉ incident lead mới quyết định tiếp tục ở một bước hẹp hơn sau khi nguyên nhân halt đã phân loại; không "thử lại cho qua", không tự mở lại, không hạ severity để né halt. Ba hệ mã dưới đây không đồng nhất một-một: bảng này là ánh xạ nối để tra cứu, và khi các hệ chồng nhau thì áp điều kiện **hẹp hơn/kín hơn** trong số các mô tả khớp tình huống quan sát được.

| Nhóm halt trong runbook này | S40-T06 (recovery) | S40-T07 (rollout) | S39-T02 H-1…H-10 | Điều kiện quan sát được |
| --- | --- | --- | --- | --- |
| Vào ca / phạm vi / liên lạc | HALT-01 | RB-HALT-01 | H-1, H-9 | Thiếu entry đã ký, vai vắng mặt chưa gán, cửa sổ hết hạn, mất liên lạc với authority, không phân biệt được lab/target với dữ liệu thật, không điều khiển được mọi producer/relay, worker còn lease/đang commit |
| Quan sát độc lập và toàn vẹn state | HALT-02 | RB-HALT-02, RB-HALT-07 | H-3, H-4, H-10 | Observer không đọc được hoặc snapshot mâu thuẫn không truy được, witness sai bản/cohort lệch đã ghi, double-commit/mutation nửa vời, rò rỉ xuyên tenant, lịch sử/điểm phục hồi bị viết lại, bất đồng vai không giải quyết được bằng snapshot observer |
| Backup / rollback point | HALT-03 | RB-HALT-03 | H-8 | Backup bằng copy thô khi writer còn chạy, digest/inventory không khớp, thiếu phần bắt buộc, chỉ còn backup chưa restore-test, rollback point thiếu/sai digest, snapshot sau restore không khớp baseline |
| Artifact / pin / profile / migration | HALT-04 | RB-HALT-03, RB-HALT-04 | H-6 | Artifact/pin thiếu hoặc sai digest, channel không allowlist, mapping/schema/codec không tương thích, profile trôi khỏi pin đã ký chưa re-pin, migration breaking/gate sau apply không xanh, cần hạ marker/reverse migration để đi tiếp |
| Authority / credential / observer-write | HALT-05 | RB-HALT-05 | H-2, H-9 | Authority không truy cập được hoặc stale, anchor mất/không khớp, quyền bị mất/thu hồi, credential cũ không kiểm được thu hồi, observer có quyền write |
| UNKNOWN / receipt / redrive | HALT-06 | RB-HALT-06 | H-5 | Reconcile trả `UNKNOWN` chưa kết luận được, receipt thiếu/khác intent/không tin cậy/retention mơ hồ, cần redrive hoặc sửa tay state để đi tiếp |
| Dữ liệu cấm và secret lộ | HALT-07 | RB-HALT-07 | H-7 | Secret/DSN/raw payload xuất hiện trong output/log/ticket, dữ liệu ngoài danh mục đã duyệt (RB-PREREQ-04), workload ngoài phạm vi đã ký |

Entry-lại sau halt: nguyên nhân phải được phân loại và ghi trong ticket trước; lần chạy/thao tác lại chỉ hợp lệ khi ticket ghi rõ điều gì thay đổi so với lần trước (S40-T06 §9). Halt chưa đóng bằng evidence thì phạm vi liên quan giữ đóng vô thời hạn theo draft này — không có hạn tự mở.

## 6. Recovery và rollback — hai đường tách bạch, cộng forward-fix

Nhầm lẫn hai đường là lỗi nguy hiểm nhất của vận hành rollout: rollback app thành công không có nghĩa dữ liệu lành, và restore backup không có nghĩa default đã quay về bản cũ. Incident lead tuyên bố đường đã chọn trong ticket (§3 bước 6); không có tuyên bố rõ ràng thì giữ nguyên trạng thái hiện tại và escalate.

| Khía cạnh | (a) Rollback app — theo S40-T07 §5 | (b) Restore dữ liệu — theo S40-T06 §2–§5 | (c) Forward-fix |
| --- | --- | --- | --- |
| Đối tượng đổi | Default artifact cho **request mới** qua channel đã hỗ trợ | Nội dung DB/file: dựng target mới cô lập, phục hồi backup đã verify vào đó | Bản candidate/target hiện hành sau khi đã duyệt sửa tiếp |
| Marker schema | Giữ nguyên version hiện hành; không reverse migration | Theo marker trong bản restore tại target đích mới | Theo marker hiện hành hoặc migration additive qua cổng S40-T07 §4 |
| Pending | Chạy tiếp bằng pin đã lưu của từng execution, không theo default mới | Resolve lại bằng exact revision + reauthorize tại target đích | Giữ pin đã lưu; không retarget |
| Lịch sử ledger/outbox/audit | Nguyên vẹn trên file sống; digest điểm phục hồi không đổi làm bằng chứng | Đối chiếu với baseline bằng observer tại target đích; hệ quả outbox/receiver theo S40-T06 ca E | Nguyên vẹn; không viết lại lịch sử để làm như sự cố chưa xảy ra |
| Khi dùng | Candidate lỗi/nghi ngờ nhưng dữ liệu và schema lành; cần chặn request mới đi bản lỗi ngay | Dữ liệu mất/hỏng/sai hoặc cần quay về điểm phục hồi đã verify | Không có restore point đã verify, hoặc rollback không khả thi (thiếu B1/closure, schema breaking) — giữ đóng rồi sửa tiếp sau duyệt |
| Cấm kèm theo | Restore đè file sống, hạ marker tay, sửa pin/ledger tay | Ghi đè nguồn đang chạy; restore business-only thiếu ledger/audit rồi mở engine | Forward-fix ngầm không ghi ticket, hoặc dùng nó thay cho proof ở §7 |

Trật tự thực thi chung cho cả ba đường: dừng ghi/relay theo §3 bước 3; chụp snapshot mốc (§3 bước 4); thực hiện đường đã chọn bằng cơ chế đã hỗ trợ của S40-T06/S40-T07 (runbook này không chép lại lệnh lab); proof độc lập theo §7; chỉ incident lead duyệt mở lại từng phần — admission cho request mới trước, relay/worker sau cùng và chỉ khi receiver owner xác nhận dedup/receipt. Redrive nằm ngoài cả ba đường mặc định: chỉ qua API đã hỗ trợ (preview → authorize, actor/reason/audit, đúng intent đã commit, không live worker lease, receipt/retention đã xác minh độc lập) với phê duyệt riêng của incident lead + receiver owner; cần redrive để "dọn" ca là halt nhóm UNKNOWN/receipt ở §5.

Pending/replay exact (áp dụng cho đường a và c, và resolve lại ở đường b): host kiểm digest pin → đối chiếu request key với ledger → `resolve()` bằng artifact chính xác trong allowlist → mới chạy handler trong environment của revision đã pin. Sau final commit, exact-resolve của durable locator stale theo thiết kế: dùng resume + record-reconcile trên request key gốc, không claim exact-resolve. Giới hạn này phải ghi trong evidence của ca.

## 7. Checklist mở lại — ai làm gì, evidence nào, trước khi mở lại bất kỳ phần nào

Không mở lại phần nào cho tới khi mọi hàng áp dụng cho phần đó đã xanh bằng evidence độc lập. "Xanh" ở đây là số đo quan sát được của hàng đó, không có ngưỡng thời gian tự đặt. Người thực thi và người ký/xác minh ở hai cột khác nhau theo thiết kế; incident lead duyệt mở lại ở hàng cuối và không tự ký thay các hàng proof.

| # | Kiểm trước khi mở lại | Thực thi (vai) | Ký/xác minh độc lập (vai) | Evidence tối thiểu | Nối halt |
| --- | --- | --- | --- | --- | --- |
| 1 | Nguyên nhân halt/severity đã phân loại; nếu chạy lại thì ticket ghi điều gì thay đổi so với lần trước | Incident lead | Observer | Phân loại trong ticket kèm mã halt §5 | H-1…H-4, H-10 |
| 2 | Snapshot sau xử lý khớp kỳ vọng so với mốc trước xử lý: nghiệp vụ, ledger, approvals/decisions/audit, outbox, schema marker, tenant canary; không double-commit, không mutation nửa vời, không rò rỉ xuyên tenant | Host/DB operator | Observer | Snapshot giảm nhạy cảm trước/sau + đối chiếu từng hạng mục | HALT-02, RB-HALT-02/07, H-3, H-4 |
| 3 | Đường recovery đã chứng minh: rollback app có witness đúng bản cho request mới và pending đúng pin; hoặc restore có proof bốn mặt data/authority/pin/reconcile tại target đích theo S40-T06 §5 | Operator của đường đã chọn (§6) | Observer | Kết quả proof theo từng mặt, ghi đúng phạm vi claim (exact-resolve chỉ ở pending) | HALT-03…06, RB-HALT-03…06, H-5, H-8 |
| 4 | Authority/credential: session reauthorize từ đầu dưới grants hiện hành; credential cũ bị từ chối, credential mới dùng được qua thao tác thật; restore authority có `check-restore` sạch | Security/credential owner | Observer | Kết quả kiểm từ chối/chấp nhận bằng thao tác thật, không kèm secret | HALT-05, RB-HALT-05, H-2 |
| 5 | Pin/artifact/profile còn đúng pin đã ký: digest khớp, channel allowlist, closure còn retention, schema mapping/codec tương thích, marker không bị hạ | Framework operator / host operator | Observer | Manifest pin + kết quả resolve trước handler cho từng pending liên quan | HALT-04, RB-HALT-03/04, H-6 |
| 6 | `UNKNOWN`/receipt đã kết luận: reconcile trên request key gốc cho kết quả rõ ràng, replay lần hai `deduplicated` không đổi observer; phần chưa kết luận được vẫn đóng/quarantine và ghi mở | Framework operator | Observer + receiver owner (nếu có effect) | Kết quả reconcile từng request key; danh sách phần còn đóng | HALT-06, RB-HALT-06, H-5 |
| 7 | Receiver (nếu ca có effect ra ngoài): receipt/effect xác minh từ store độc lập, dedup/retention xác nhận trước khi relay mở | Receiver owner | Observer | Xác nhận receipt scope từ receiver store, không suy từ outbox/telemetry/ACK | HALT-06, RB-HALT-06 |
| 8 | Quyền của ca đã đóng đúng: observer chỉ read-only (kiểm bằng thao tác ghi bị từ chối), quyền tạm đã thu hồi hoặc ghi rõ còn giữ tới khi nào | Security/credential owner | Observer | Kết quả kiểm write-bị-từ-chối + danh sách quyền còn hiệu lực | HALT-05/07, H-2, H-7 |
| 9 | Không secret/DSN/raw payload ngoài danh mục trong ticket/log/evidence của ca; phần lộ nếu có đã halt và xử lý theo §8 | Mọi vai tham gia ca | Security/credential owner | Quét danh mục trường đã lưu so với RB-PREREQ-04 | HALT-07, RB-HALT-07, H-7 |
| 10 | Quyết định mở lại ghi tường minh: phần được mở (admission trước, relay/worker sau cùng), target, revision/digest, cohort nếu là rollout, và phần vẫn đóng | Incident lead | Service owner nhận bằng văn bản (§9) | Dòng quyết định trong ticket ký bởi incident lead | Toàn bộ §5 |

## 8. Escalation

Escalation trong draft này là chuyển **trạng thái giữ đóng + hồ sơ** tới đúng vai owner, không phải tự mở rộng quyền hay tự xử lý thay owner đó. Mọi kênh/thời hạn liên lạc thật chờ RB-PREREQ-01; tới khi đó escalation dừng ở việc ghi ticket đúng vai `CHƯA GÁN` và giữ đóng.

| Trigger | Escalate tới (vai, CHƯA GÁN) | Giữ trạng thái gì trong lúc chờ |
| --- | --- | --- |
| Chưa phân loại được severity/halt, hoặc bất đồng vai không giải quyết được bằng snapshot observer | Incident lead, rồi service owner | Đóng ở mức hẹp nhất đã quan sát được; snapshot observer là mốc sự thật (H-10) |
| `UNKNOWN` chưa kết luận, receipt thiếu/khác intent, cần redrive | Framework operator + receiver owner | Relay/admission liên quan đóng; quarantine; không redrive mù |
| Authority stale/mất liên lạc, credential không kiểm được thu hồi, observer có write | Security/credential owner + incident lead | Phần cần quyền đó đóng; không cấp lại quyền tại chỗ ngoài cơ chế đã duyệt (H-2) |
| Artifact/pin/profile/marker lệch pin đã ký | Host/DB operator + framework operator | Dừng mutation trên ô chịu tác động; chờ re-pin (H-6) |
| Migration breaking bị từ chối nhưng vẫn cần đi tiếp, hoặc lịch sử/điểm phục hồi bị viết lại | Incident lead + host/DB operator + service owner | Giữ nguyên hiện trạng để disposition; không restore lần hai tự ý (H-8) |
| Secret/dữ liệu ngoài danh mục xuất hiện | Security/credential owner + owner dữ liệu của danh mục RB-PREREQ-04 | Dừng chạm dữ liệu đó; không lan truyền evidence thô; halt nhóm dữ liệu cấm |
| Hết cửa sổ trực hoặc mất liên lạc với authority/owner có thẩm quyền | Incident lead thay thế; chưa có thì service owner | Giữ dừng toàn bộ phần liên quan; không mở lại, không đi tiếp bước mutation (H-9) |
| Cần chuyển đường recovery (§6), redrive, hoặc mở lại ngoài phạm vi đã duyệt | Incident lead + owner của boundary liên quan (hai người) | Giữ đường hiện tại đã tuyên bố; không tự chuyển đường |

## 9. Evidence pack, bàn giao và teardown

Evidence bàn giao cho incident lead/service owner gồm: incident/run ID + thời điểm UTC; severity draft và mã halt đã gặp; profile + revision/digest/inventory candidate; backup/restore reference (digest + inventory, không kèm dump); snapshot mốc và snapshot sau xử lý đã giảm nhạy cảm (counts/statuses/keys đã che theo danh mục RB-PREREQ-04); kết quả từng hàng §7; đường recovery đã chọn và quyết định mở/đóng từng phần; owner từng boundary (ghi `CHƯA GÁN` cho tới khi RB-PREREQ-03 đủ); danh sách phần còn đóng/quarantine. Không kèm raw payload, credential, DSN, dump nhạy cảm hay giá trị thô ngoài danh mục đã duyệt.

Người nhận bàn giao xác nhận bằng văn bản trước khi ca được tính là đóng. Kết quả không đạt không được sửa bằng cách chạy lại một mình: chạy lại chỉ hợp lệ khi nguyên nhân đã phân loại và ticket ghi rõ điều gì thay đổi (S40-T06 §9). Teardown cuối ca: thu hồi credential tạm và kiểm chứng từ chối (§4 bước 5), gỡ scratch/target tạm của lab nếu ca là diễn tập, và ghi rõ backup/evidence được giữ theo retention đã duyệt ở RB-PREREQ-01 — không lựa chọn ngầm.

Mẫu trường ticket tối thiểu (chỉ metadata, không bí mật):

- `incident_id` / `run_id`, `started_at_utc`, `severity_draft`, `halt_codes`
- `profile`, `target`, `candidate_revision`, `candidate_digest`
- `roles` (tên vai + trạng thái gán), `declared_scope`, `recovery_path` (a/b/c ở §6)
- `proof_refs` (từng hàng §7), `open_parts` (phần còn đóng), `reopen_decision`, `handover_ack`

## 10. Truy vết nguồn (trace)

| Khẳng định trong runbook này | Nguồn |
| --- | --- |
| Vai trò, quyền tối thiểu, thứ tự dừng ghi, backup/restore cô lập, pending/`UNKNOWN`, rollback/redrive, rotate credential, bàn giao; bảng owner "Chưa gán" là trạng thái đúng hiện tại | `docs/dev/recovery-runbook.md` §Ranh giới–§6 và bảng chủ sở hữu cuối trang |
| HALT-01…07; PREREQ-ENV-01…06; proof bốn mặt data/authority/pin/reconcile; ca D authority rollback + anchor ngoài backup; ca E outbox/receiver; teardown và evidence bàn giao | `artifacts/sprint-40/workers/S40-T06-A1-procedure.md` §0–§11 |
| RB-HALT-01…07; canary theo stage và điều kiện thăng/halt; safe default rollback với pending/replay exact; bảng rollback app vs restore dữ liệu; migration preflight/apply và breaking denied | `artifacts/sprint-40/workers/S40-T07-A1-procedure.md` §0–§12 |
| H-1…H-10 với hành động ngay và entry-lại sau halt; quyết định mở lại/giữ dừng không tự mở lại; không gate số | `artifacts/sprint-39/workers/S39-T02-A1-procedure-containment.md` §7–§8; kế thừa nguyên vẹn qua kit S39-T03 |
| SEC-01…SEC-15 còn mở; phân mức finding là để owner phê chuẩn; không đặt ngưỡng số/SLO thay owner; recheck trên exact candidate | `artifacts/sprint-40/workers/S40-T05-A1-register.md` §5–§7 |
| Pin bền cạnh execution; resume kiểm digest → request key → resolve → handler; bảng mã operator khi pin/artifact/schema lệch | `docs/dev/rollout-pending.md` §1–§3 |
| Preflight shadow không đổi file sống; backup trước DDL; marker một hàng cho toàn file; marker không pin artifact; breaking bị từ chối trước DDL | `docs/dev/schema-migration.md` |
| Anchor authority nằm ngoài backup; `check-restore`/`verify-restore`/`recover`; credential qua terminal trusted | `docs/dev/host-operations.md` |
| Chỉ lane Windows/Python 3.13/SQLite có PASS local trên exact candidate; profile khác `BLOCKED`; candidate phải pin lại tại thời điểm chạy | `artifacts/sprint-40/workers/S40-T04-A1-mapping.md`; `S40-T03-A1-provenance.md`; `S40-T01-A1-matrix.md` |

Giới hạn phải ghi kèm mọi lần dùng runbook này: không PITR/HA/zero-downtime claim; ngoài lane `[host]` đã có evidence thì không claim profile nào; mọi finding SEC-01…SEC-15 vẫn mở chờ OD-M6-03; runbook không đóng residual KO-ACL cùng-SID, traverse hay F09 audit partial của các dossier trước.

## 11. Checklist operator (mỗi mục gắn RB-PREREQ)

- [ ] `RB-PREREQ-01` — OD-M6-03 đã chốt phạm vi, retention, kênh thông báo/escalation; chưa chốt thì dừng ở `BLOCKED — CHƯA GÁN`.
- [ ] `RB-PREREQ-02` — Profile/candidate pin lại đúng exact candidate sẽ xử lý; không kế thừa digest cũ một cách mù.
- [ ] `RB-PREREQ-03` — Bảng §1 đã điền tên + thay thế; mọi ô còn `CHƯA GÁN` là chưa được thao tác thật.
- [ ] `RB-PREREQ-04` — Danh mục dữ liệu được chạm đã duyệt; không ai đưa secret/DSN/raw payload vào ticket/log/evidence.
- [ ] `RB-PREREQ-05` — Observer độc lập read-only đã dựng trước thao tác ghi và đã kiểm write bị từ chối.
- [ ] `RB-PREREQ-06` — Ghi rõ "không ngưỡng số cho ca này" hoặc đính kèm phương pháp đo đã duyệt; không tự đặt SLO/giờ phản hồi.
- [ ] Incident lead đã tuyên bố severity draft, phạm vi đóng và đường recovery (§6) trong ticket.
- [ ] Đã dừng admission → consumer retry → worker/launcher → relay; không kill giữa giao dịch mà không ghi `UNKNOWN`.
- [ ] Observer đã chụp snapshot mốc trước mọi sửa đổi; snapshot là mốc sự thật khi bất đồng vai.
- [ ] Halt đã đối chiếu §5 (cả ba hệ mã); phần liên quan giữ đóng, không thử lại cho qua.
- [ ] Cấp quyền (§4) đã qua phê duyệt hai vai và được kiểm bằng thao tác thật, kể cả từ chối của credential cũ.
- [ ] `UNKNOWN`/receipt xử lý bằng reconcile trên request key gốc; chưa kết luận thì quarantine/escalate, không redrive mù, không sửa tay state.
- [ ] Toàn bộ hàng §7 áp dụng cho phần định mở lại đã xanh bằng evidence độc lập; incident lead mới ký mở lại từng phần.
- [ ] Evidence pack §9 đã bàn giao, người nhận xác nhận bằng văn bản, mọi phần còn đóng được liệt kê không giấu.
- [ ] Teardown: credential tạm đã thu hồi + kiểm chứng, scratch đã gỡ, retention của backup/evidence ghi theo RB-PREREQ-01.
