# S40-T10-A1 · Phương pháp + khung đối chiếu giá trị sản phẩm (PREP ONLY)

- **Task / attempt / agent:** S40-T10 / S40-T10-A1 / `S40T10Compare` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T10-C1, rồi worker commit + push sau PASS; freeze scope từ `ready_for_review`)
- **Base:** `8e35a49` (HEAD tại thời điểm dispatch; worktree còn thay đổi của Main/người khác — xem record)
- **Trạng thái tài liệu:** **PREP ONLY — chưa có baseline tương đương, không suy ưu thế, không bịa số**

> **Hạn chế chi phối toàn bộ tài liệu:** Chưa tồn tại baseline A (Python/service + SQL) hay baseline B (Semantic Web + app logic) nào được dựng và chạy trên cùng yêu cầu/fixture/invariants/môi trường với Codology. Mọi ô của A và B trong khung dưới đây vì thế là `NOT EVALUATED`. Cột Codology chỉ điền được từ evidence S36–S40 đã review trong phạm vi đã khai. Không ô nào trong tài liệu này được dùng để suy ra Codology tốt/xấu hơn một baseline chưa chạy.

## 1. Criterion và trace

- `docs/sprint-plans/sprint-40.md` dòng nghiệm thu: đối chiếu theo §83–86 trên yêu cầu tương đương — correctness/security trước DX, effort đổi luật, portability và runtime overhead; thiếu baseline thì ghi thiếu, không suy ưu thế.
- `docs/sprint-plans/sprint-40.md` T10: so sánh Python/service + SQL, Semantic Web + app logic và Codology theo cùng yêu cầu/fixture/invariants/môi trường; baseline tương đương CHƯA CÓ → ghi hạn chế (chờ OD-M6-04). Phụ thuộc ghi "S39 + phương pháp đối chiếu theo OD-M6-04".
- `docs/official/17-evaluation-and-success-criteria.md` §83: ba cách xây cùng một nghiệp vụ trên một business domain có functional requirements tương đương; không cố tình xây baseline kém chất lượng để làm Proposed C trông tốt hơn.
- §84: 14 evaluation dimensions (readability, authoring effort, boilerplate, maintainability, traceability, correctness, security, consistency, testability, reusability, portability, introspection, observability, runtime overhead).
- §85: 12 candidate acceptance items (shared semantic model, shared action semantics, authorization enforcement, business validation, transactional mutation, auditability, metadata introspection, backend capability checks, adapter substitution, business-rule evolution, developer tooling, AI consumption) — ghi rõ trong nguồn là "danh sách acceptance criteria dự kiến, chưa phải những tests đã được thực hiện" ở thời điểm roadmap viết; trạng thái chạy thực tế từng mục được đối chiếu lại ở §4 dưới đây từ evidence S37–S38.
- §86 (North Star): thước đo là developer xây được operational business layer đúng đắn, dễ đọc, dễ kiểm thử, dễ bảo trì, chia sẻ giữa nhiều consumer với ít effort hơn bao nhiêu — câu hỏi định hướng, không phải kết quả đã đo.
- S39 (pilot, PREP ONLY, verdict NO-GO): S39-T03 kit thu evidence workflow và S39-T04 package DX cho developer ngoài nhóm đều **chưa chạy live** (0 coverage live ở 9 chiều theo S39-T05). Pilot vì vậy không cung cấp số DX/effort đối chiếu được; xem §3.3.
- S40-T01…T09: ma trận hỗ trợ, public API, provenance, CI profile, security register, recovery/rollout procedure, runbook và transition draft — tất cả PREP ONLY ở mức live (procedure/draft đã review; live rehearsal giữ route F). Chúng điền được một phần cột Codology về vận hành/security ở §5, không điền được ô A/B nào.
- OD-M6-04: owner chốt baseline đối chiếu tương đương và cách xử lý evidence thiếu, sau đó mới quyết release riêng; thiếu bằng chứng bắt buộc thì vẫn NO-GO. Tài liệu này **không** thay quyết định đó.

## 2. Phương pháp đối chiếu (áp dụng khi OD-M6-04 chốt baseline)

### 2.1 Nguyên tắc so sánh công bằng (§83)

Một lượt đối chiếu chỉ hợp lệ khi cả ba phía cùng thỏa các điều kiện sau. Thiếu bất kỳ điều kiện nào thì lượt đó chỉ được ghi `NOT EVALUATED` hoặc `GAP`, không được điền số một phía rồi so với khoảng trống của phía kia.

- **Cùng functional requirements:** một đặc tả nghiệp vụ duy nhất, viết trước khi dựng bất kỳ phía nào, gồm tập Object/Action, invariant, principal và các case deny/failure bắt buộc (§4). Không phía nào được thêm yêu cầu riêng lẻ làm lợi thế.
- **Cùng fixture:** cùng dữ liệu seed, cùng principals, cùng payload, cùng kịch bản lỗi tiêm vào (mutation thứ hai thất bại, revoke giữa bước, restart giữa invoke, provider read-only). Fixture là artifact có hash/commit, dùng chung nguyên văn.
- **Cùng invariants:** bộ kiểm chứng chạy trên cả ba phía không sửa theo phía; mỗi invariant cho kết quả PASS/FAIL/NOT_CHECKED tách bạch, trong đó `NOT_CHECKED` không được tính là PASS.
- **Cùng môi trường:** cùng profile đã khai trong S40-T01/T04 (Python/OS/backend nằm trong ma trận được duyệt tại thời điểm chạy), cùng phiên bản pin của dependency, cùng cách đo. Đổi môi trường giữa các phía làm mất hiệu lực phép so.
- **Baseline không bị dựng kém có chủ ý:** mỗi baseline do người có năng lực thực hiện stack đó xây, được review chất lượng như code thật (không cố tình thiếu validation/transaction/index ở một phía). Đây là yêu cầu trực tiếp của §83.
- **Effort ghi trung thực:** thời gian và số nơi phải sửa được ghi trong lúc làm (log có mốc), không hồi tưởng. Người làm mỗi phía và người kiểm chứng nên tách vai theo tiền lệ S37 (builder không tự nghiệm thu); nếu không tách được thì khai rõ trong báo cáo.

### 2.2 Thứ tự ưu tiên khi đọc kết quả (correctness/security trước DX)

§84 liệt kê 14 chiều ngang hàng về mặt tên gọi; thứ tự đọc kết quả cho quyết định không ngang hàng:

1. **Correctness + Security là điều kiện chặn.** Invariant sai hoặc unauthorized operation không bị chặn ở một phía thì phía đó không được "bù" bằng DX/effort thấp hơn. Chiều này đọc trước mọi chiều còn lại.
2. **Consistency khi failure/concurrency** đứng ngay sau: cùng một lỗi tiêm vào phải cho cùng kết quả quan sát được (rollback sạch, không double-commit) ở cả ba phía.
3. **Effort đổi luật + Maintainability** (§84): đổi một business rule phải sửa bao nhiêu nơi — đo bằng số file/module chạm và thời gian, trên cùng một thay đổi luật được định nghĩa trước (ví dụ đổi approval rule như §85 business-rule evolution). Đây là chiều DX quan trọng nhất theo criterion S40.
4. **Traceability / Observability / Introspection:** truy được dependency và giải thích được execution failure tới đâu; lấy được schema mà không đọc toàn bộ source.
5. **Readability / Authoring effort / Boilerplate / Reusability / Portability:** ghi nhận định tính có evidence (developer ngoài nhóm thực hiện bài tập thêm Object/Action theo gói S39-T04 khi được phép chạy) và đếm được khi đo được (số dòng lặp cross-cutting), không cho điểm cảm tính không có biên bản.
6. **Runtime overhead + Vận hành** đọc cuối và chỉ khi có phương pháp đo được duyệt: overhead tính trên cùng workload, cùng phần cứng/profile, cùng số lượt lặp và khoảng tin cậy khai rõ. **Không có số latency/throughput nào trong tài liệu prep này** và không được suy từ log chạy chức năng của một phía.

### 2.3 Protocol từng lượt chạy (đề xuất cho OD-M6-04, chưa thực hiện)

Các bước sau là phương pháp để lượt chạy tương lai đi qua; attempt này không chạy bước nào trong số chúng trên baseline.

1. Owner chốt theo OD-M6-04: stack/version cụ thể của A và B, workload nghiệp vụ, fixture, invariants, môi trường/profile, cách đo effort và runtime, tiêu chí xử lý ô thiếu evidence.
2. Đóng băng đặc tả + fixture + bộ kiểm invariant vào một commit riêng; cả ba phía tham chiếu đúng commit đó.
3. Dựng A, B, C độc lập từ đặc tả đã đóng băng; ghi commit hash và môi trường của từng phía.
4. Chạy cùng bộ invariant (§4) trên cả ba phía bằng cùng một runner hoặc runner tương đương đã khai; lưu log thô, exit code và báo cáo theo từng invariant.
5. Chạy bài tập đổi luật chung (một thay đổi business rule định nghĩa trước) và ghi số nơi chạm + thời gian theo log.
6. Chạy bài tập thêm Object/Action mới cho developer không thuộc nhóm tác giả của phía đó (nếu OD cho phép), theo gói S39-T04.
7. Chỉ đo runtime overhead sau khi có workload đo và phương pháp đo được duyệt; ghi điều kiện đo cạnh mỗi con số.
8. Lập bảng kết quả theo khung §3 với trạng thái từng ô (`PASS`/`FAIL`/`NOT_CHECKED`/`NOT EVALUATED`/`GAP`) và đường dẫn evidence; ô thiếu giữ nguyên trạng thái, không điền thay bằng suy luận kiến trúc.
9. Review độc lập đọc lại bảng và log thô trước khi bất kỳ claim ưu thế nào được viết.

### 2.4 Cách nhìn §86

Câu hỏi North Star — xây business layer đúng đắn, dễ đọc, dễ kiểm thử, dễ bảo trì, chia sẻ được giữa nhiều consumer với ít effort hơn bao nhiêu — là câu hỏi mà khung §3 tổ chức bằng chứng để trả lời sau này. Ở trạng thái prep, câu hỏi đó **chưa có đáp án định lượng**: S36–S40 chứng minh được một số tính chất đúng đắn/bảo mật/nhất quán của Codology trong phạm vi lab đã khai, và chứng minh effort nội bộ của các thay đổi đã làm được ghi lại ở từng sprint; nhưng không có số effort/latency tương đương của A/B để đặt vào tử số/mẫu số của phép so.

## 3. Khung so sánh ba phía

### 3.1 Ba phía theo §83

| Phía | Định nghĩa nguồn (§83) | Cách dựng dự kiến cho lượt chạy tương lai (chưa thực hiện) | Trạng thái trong attempt này |
| --- | --- | --- | --- |
| **A — Baseline Python** | Python application, SQLAlchemy và business services thông thường | Service Python dùng SQLAlchemy trên cùng backend quan hệ, business logic trong service layer, validation/authorization/check transactional viết trong tầng service theo thực hành thông thường | `NOT EVALUATED` — chưa dựng, chưa chạy |
| **B — Baseline Semantic Web** | Semantic Web-based ontology kết hợp application logic | Ontology (định nghĩa ngữ nghĩa bằng công nghệ Semantic Web) kết hợp application logic viết tay để thi hành invariant và nghiệp vụ | `NOT EVALUATED` — chưa dựng, chưa chạy; stack/version cụ thể chờ OD-M6-04 |
| **C — Codology (Proposed C)** | Ontology as Code Framework | — (sản phẩm hiện hữu trong repo) | Điền được một phần từ S36–S40 trong phạm vi §5; phần còn lại `NOT EVALUATED`/`GAP` |

Cột "cách dựng dự kiến" chỉ mô tả điểm bắt đầu để OD-M6-04 chốt; nó không phải kết quả và không được trích như evidence của A/B.

### 3.2 Bảng chiều §84 — trạng thái điền được

Bảng dưới đây ghi trạng thái từng chiều cho mỗi phía. Ô điền được của C dẫn tới nguồn S36–S40; mọi ô của A/B đều `NOT EVALUATED` vì chưa có lượt chạy tương đương. Chi tiết evidence của C ở §5.

| Chiều (§84) | A · Python/SQL | B · Semantic Web | C · Codology | Ghi chú thứ tự đọc |
| --- | --- | --- | --- | --- |
| Correctness | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.1) | Đọc trước; điều kiện chặn |
| Security | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần, còn finding mở (§5.2) | Đọc trước; điều kiện chặn |
| Consistency | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.1) | Sau correctness/security |
| Maintainability (effort đổi luật) | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần nội bộ (§5.3) | Chiều DX ưu tiên theo S40 |
| Authoring effort | `NOT EVALUATED` | `NOT EVALUATED` | `NOT EVALUATED` (chưa có developer ngoài nhóm chạy live) | Cần S39-T04 được phép live |
| Boilerplate | `NOT EVALUATED` | `NOT EVALUATED` | `NOT EVALUATED` (chưa đếm trên fixture chung) | Đếm được khi có fixture chung |
| Readability | `NOT EVALUATED` | `NOT EVALUATED` | `NOT EVALUATED` (định tính, chưa có biên bản độc lập) | Không cho điểm cảm tính |
| Traceability | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.4) |  |
| Testability | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.4) |  |
| Reusability | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.4) |  |
| Portability | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần trong ma trận (§5.5) | Đổi adapter chưa chạy đối chiếu |
| Introspection | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.4) |  |
| Observability | `NOT EVALUATED` | `NOT EVALUATED` | Điền một phần (§5.4) |  |
| Runtime overhead | `NOT EVALUATED` | `NOT EVALUATED` | `NOT EVALUATED` — không có số đo đối chiếu được | Chỉ đo khi có phương pháp được duyệt |

### 3.3 Vì sao ô DX/effort của C vẫn trống dù S39 đã soạn kỹ thuật

S39-T04 là package bài tập DX cho developer ngoài nhóm (297 dòng, review PASS) nhưng ghi rõ "không live; DX live chờ OD-M5-01". S39-T05 xác nhận coverage live = 0 ở 9 chiều. Do đó effort/thời gian/readability của C từ người ngoài nhóm tác giả là `NOT EVALUATED` trong attempt này — điền thay bằng cảm nhận của nhóm tác giả sẽ phá vỡ tính đối chiếu được quy định ở §2.1.

## 4. Ma trận invariant dùng chung (đề xuất theo §85, trạng thái điền được cho C)

Mỗi hàng là một invariant nhóm §85. Cột C chỉ ghi trạng thái đã có evidence S37–S38 trong phạm vi của evidence đó; A/B là `NOT EVALUATED` cho mọi hàng. Khi OD-M6-04 chạy lượt thật, cùng bảng này được dùng nguyên văn cho cả ba phía và thêm cột commit/log của từng phía.

| # | Invariant (§85) | Case kiểm tối thiểu cho lượt chạy chung | C · Codology (evidence hiện có) | A | B |
| --- | --- | --- | --- | --- | --- |
| I-01 | Shared semantic model | Ba consumer (SDK, host/API, AI) đọc cùng Object Type contract | Điền một phần: S38-T03 46 PASS + 1 NOT_CHECKED trên 3 consumer thật cùng semantics | `NOT EVALUATED` | `NOT EVALUATED` |
| I-02 | Shared action semantics | Cùng Action invoke từ nhiều consumer dùng chung business logic, commit đúng 1 lần | Điền một phần: S38-T03/T09 (replay cùng execution, đúng 1 commit) | `NOT EVALUATED` | `NOT EVALUATED` |
| I-03 | Authorization enforcement | Principal không quyền bị từ chối tại runtime, không mutation | Điền một phần: S38-T04 26 PASS (16 deny), cross-tenant hai chiều, revoke giữa bước | `NOT EVALUATED` | `NOT EVALUATED` |
| I-04 | Business validation | Đối tượng ở trạng thái không hợp lệ không được approve/transition | Điền một phần qua S38-T04/T06 deny paths trong phạm vi vector đã chạy | `NOT EVALUATED` | `NOT EVALUATED` |
| I-05 | Transactional mutation | Mutation thứ hai thất bại → mutation đầu rollback trên backend transactional | Điền một phần: S38-T05 lỗi-giữa-invoke rollback sạch | `NOT EVALUATED` | `NOT EVALUATED` |
| I-06 | Auditability | Truy được execution record và kết quả Action | Điền một phần: dossier S38-T07 trace F08/F12; F09 audit còn partial | `NOT EVALUATED` | `NOT EVALUATED` |
| I-07 | Metadata introspection | Lấy schema Objects/Actions không đọc toàn bộ source | Điền một phần qua consumer/host ở S37–S38 trong phạm vi đã chạy | `NOT EVALUATED` | `NOT EVALUATED` |
| I-08 | Backend capability checks | Write Action bị từ chối trên provider read-only | `GAP` — chưa thấy evidence chạy riêng mục này trong S36–S40 để điền; không suy từ I-03 | `NOT EVALUATED` | `NOT EVALUATED` |
| I-09 | Adapter substitution | Cùng contract chạy trên memory và relational providers trong tập capabilities tương đương | `GAP` — S36 tách provider và giữ parity nội bộ; chưa có lượt chạy đối chiếu adapter theo định nghĩa §85 | `NOT EVALUATED` | `NOT EVALUATED` |
| I-10 | Business-rule evolution | Đổi approval rule chỉ sửa tại shared domain layer | Điền một phần nội bộ: S38-T06 additive qua migration thật, breaking denied tại preflight; effort đổi luật chưa đo độc lập | `NOT EVALUATED` | `NOT EVALUATED` |
| I-11 | Developer tooling | Invalid definitions bị phát hiện trước khi thi hành | Điền một phần trong phạm vi contract/pin ở S37 (allowlist cứng, carve-out đã khai) | `NOT EVALUATED` | `NOT EVALUATED` |
| I-12 | AI consumption | Agent discover, validate và invoke Action hợp lệ; tự duyệt bị từ chối | Điền một phần: S37-T06 live turn thật (pending → approver ngoài decide → COMMITTED); X-01/KO-ACL chưa kiểm | `NOT EVALUATED` | `NOT EVALUATED` |

`NOT_CHECKED` trong các evidence gốc ở trên (mỗi verdict S38-T03…T06 kèm đúng 1 `NOT_CHECKED`) được giữ nguyên khi trích; xem §6.

## 5. Kết quả điền được của Codology từ S36–S40 (chỉ cột C, trong phạm vi evidence)

Mục này trả lời "điền được gì" cho cột C. Mọi con số dưới đây là số của Codology tự đối chiếu với contract/vector của chính nó trong từng sprint — **không phải số đối chiếu với A/B** và không được trình bày như lợi thế tương đối.

### 5.1 Correctness và consistency

- S38-T03: hành trình dương qua 3 consumer thật — 46 PASS + 1 NOT_CHECKED, cùng semantics pending/COMMITTED (pin `2.0.0`), approver riêng.
- S38-T04: từ chối qua host — 26 PASS (16 deny) + 1 NOT_CHECKED; cross-tenant hai chiều, revoke-giữa-bước và replay-sau-revoke đều deny không mutation.
- S38-T05: tiếp tục qua restart/lỗi — 21 PASS (11 resume) + 1 NOT_CHECKED; fresh-session resolve + reauthorize, mất receipt thì reconcile COMMITTED không double-commit, lỗi-giữa-invoke rollback sạch.
- S38-T06: upgrade trên candidate tích hợp — 23 PASS + 1 NOT_CHECKED; additive qua migration thật giữ pin và commit đúng 1 lần, breaking denied tại preflight, default không restore.
- S38-T09: wheel pin cài ngoài checkout thật; A tạo pending/thoát, B mở lại replay cùng execution đúng 1 commit; rerun độc lập khớp.
- S37-T02…T06: bốn principal qua cổng host thật (30/30), bề mặt nghiệp vụ host (44/44), app thật (31/31), automation thật (29/29) và AI consumer thật một live turn — mỗi consumer kèm focused/default suites trong phạm vi của task đó.

### 5.2 Security (điền được kèm finding mở — không đọc thành "đã an toàn")

- Enforcement đã chạy: xem I-03 ở §4 và các deny path của S38-T04.
- Nhưng S40-T05 register ghi 15 finding SEC-01…15 (1 HIGH có điều kiện, 7 MEDIUM, 7 LOW, 0 CRITICAL vô điều kiện) chưa xử lý; xử lý bắt buộc chờ OD-M6-03.
- Residual đã khai từ trước giữ nguyên: KO-ACL `NOT_CHECKED` (vector consumer không với tới DB/authority trực tiếp qua ACL chưa kiểm, X-01), traverse `NOT EVALUATED` ở P38-INT, F09 audit partial của dossier S38-T07.
- Vì các finding/residual này còn mở, cột Security của C ở §3.2 chỉ là "điền một phần"; một lượt đối chiếu thật phải chạy cùng security vector trên A/B rồi mới đọc được chiều này.

### 5.3 Maintainability và effort nội bộ đã ghi

- S36: restructure không đổi hành vi trên 4 hotspot (complexity `resource_plans` 65→3, `execute_route` 62→6, `fetch` 47→4, `invoke` 42→13), parity baseline→candidate giữ (0/113 baseline thiếu trong 261), default suite 261–262. Đây là effort refactor nội bộ đã đo bằng complexity và số test giữ được — hữu ích như baseline nội bộ, không phải effort đổi luật đối chiếu với A/B.
- S38-T06 cho thấy đường additive/breaking-denied cho thay đổi contract trên candidate tích hợp (xem I-10). Số nơi chạm của một lần đổi luật nghiệp vụ bởi người ngoài nhóm chưa được đo.

### 5.4 Traceability, testability, reusability, introspection, observability

- S38-T07 dossier: trace F13/F08/F09(partial)/F12 tới candidate/vector/review/commit; đếm 16 report khớp độc lập; residual R1–R7 khai đủ; verdict M4 MỞ.
- S36-T06/T07: selector theo tầng test (`test_tiers.json`) và runner fail-closed — test chạy độc lập theo tier trong phạm vi repo.
- S37: cùng một contract phục vụ app, automation và AI consumer qua host (xem §5.1) — reusability trong phạm vi 3 consumer đã chạy, không suy ra "nhiều consumer tùy ý".
- Observability/introspection chỉ điền trong phạm vi execution record và schema mà các consumer trên đã dùng; chưa có bài đo riêng theo định nghĩa §84 cho lượt đối chiếu.

### 5.5 Portability và vận hành

- S40-T01 matrix: 20 capability + 8 platform + G1–G8 (EVIDENCED 27 / EXPERIMENTAL 11 / NOT EVALUATED 29 / GAP 18) — đây là sổ trạng thái candidate hiện tại, không phải kết quả đổi adapter đối chiếu.
- Vận hành: S40-T06 (recovery procedure), S40-T07 (rollout/rollback procedure) và S40-T08 (runbook) là bản soạn sẵn đã review; live rehearsal đều BLOCKED ngoài `[host]`, ownership 19 mục CHƯA GÁN ở runbook, không có SLO/RPO/RTO được điền. Ô vận hành của C vì vậy dừng ở mức thủ tục; A/B chưa có gì tương đương để so.
- Runtime overhead: không có số đo đối chiếu được trong S36–S40 cho attempt này. Các log chạy chức năng không được tái diễn giải thành latency.

## 6. Hạn chế (bắt buộc đọc kèm mọi trích dẫn từ tài liệu này)

1. **Baseline tương đương chưa có.** A và B chưa được dựng/chạy; mọi so sánh ưu thế/nhược thế đều không có cơ sở trong attempt này. Đây là hạn chế chính, không phải chú thích phụ.
2. **Không bịa số.** Tài liệu không điền latency, throughput, giờ công hay điểm DX nào cho bất kỳ phía nào. Mọi con số xuất hiện đều truy được về evidence S36–S40 đã nêu nguồn và đúng phạm vi của nó.
3. **Evidence của C là lab-scoped.** Các PASS ở §5 chạy trên candidate/profile/vector đã khai của từng sprint; nhiều verdict kèm `NOT_CHECKED`, dossier M4 vẫn MỞ, pilot S39 chưa chạy live. Không ghép PASS giữa các profile khác nhau thành claim mạnh hơn từng evidence gốc.
4. **DX chưa có người ngoài nhóm đo.** S39-T04 mới là package chuẩn bị; readability/authoring effort của cả ba phía đều `NOT EVALUATED`.
5. **Security còn finding mở.** SEC-01…15, KO-ACL/X-01, traverse và F09 partial giữ nguyên; cột C không được đọc như chứng nhận an toàn.
6. **Vận hành chưa live.** Recovery/rollout/runbook là thủ tục đã review; chưa có diễn tập live hay owner on-call được gán.
7. **OD-M6-04 chưa chốt.** Stack/version của A/B, workload, fixture chính thức, cách đo effort/runtime và xử lý ô thiếu đều chờ owner. Khi OD-M6-04 chốt khác với đề xuất ở §2.3/§4, phương pháp ở đây phải được cập nhật theo quyết định đó, không giữ nguyên như mặc định.

## 7. Đầu vào cần từ OD-M6-04 để lượt đối chiếu thật chạy được

- Chốt định danh baseline A và B: stack, version pin, backend và người dựng đủ năng lực cho từng stack (§2.1 yêu cầu baseline chất lượng thật).
- Chốt workload nghiệp vụ + fixture + bộ invariant (bắt đầu từ §4, thêm case read-only provider cho I-08 nếu giữ mục này).
- Chốt môi trường/profile chung và cách ghi commit/hash của từng phía.
- Chốt protocol effort: ai làm bài đổi luật và bài thêm Object/Action, ghi thời gian thế nào, tách builder/checker ra sao.
- Chốt phương pháp đo runtime overhead (workload, số lặp, phần cứng/profile) hoặc quyết định hoãn chiều này thành `NOT EVALUATED` có khai báo.
- Chốt cách xử lý ô thiếu/`NOT_CHECKED` và ngưỡng chặn correctness/security trước DX theo §2.2.

## Trace nguồn

- Criterion: `docs/sprint-plans/sprint-40.md` (dòng nghiệm thu, T10, OD-M6-04); `docs/official/17-evaluation-and-success-criteria.md` §83–86.
- Pilot/DX prep: `artifacts/sprint-39/workers/S39-T03-A1-field-evidence-kit.md`, `.../S39-T04-A1-dx-package.md`, `.../S39-T05-A1-dossier-pilot-prep.md`.
- Evidence C theo sprint: `docs/sprint-plans/sprint-36.md`, `sprint-37.md`, `sprint-38.md` (dòng outcome từng task); `artifacts/sprint-40/workers/S40-T01-A1-matrix.md`, `S40-T05-A1-register.md`, `S40-T06-A1-procedure.md`, `S40-T07-A1-procedure.md`, `S40-T08-A1-runbook.md`.
- Attempt này không tạo baseline nào, không chạy test/CI/live nào và không sửa source.
