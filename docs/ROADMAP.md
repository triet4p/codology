# Codology — Định hướng sản phẩm

**Tiếp nối Developer Preview:** [Định hướng Codology 1.0.0](next-roadmap/index.md)
mở rộng hành trình từ dữ liệu đến hành động dưới đây sang compiler, IR độc lập
ngôn ngữ và SDK bản địa. [Kế hoạch triển khai](PLAN.md) theo dõi các mốc thực tế.

## 1. Giá trị đầu tiên: từ dữ liệu có sẵn đến hành động đúng nghiệp vụ

Codology là framework Python nhúng để developer mô hình hóa đối tượng, quan hệ, quyết định và hành động nghiệp vụ trên dữ liệu hiện có. Lý do để dùng Codology trước tiên là bớt phải viết lại cùng một logic trong từng ứng dụng, script tự động hóa hay công cụ AI. Trải nghiệm đầu tiên nên cho developer thấy trọn một vòng: đọc dữ liệu, hiểu đối tượng nghiệp vụ, tính ra quyết định, chạy một hành động và kiểm tra kết quả. Có thể bắt đầu trên dữ liệu mẫu cục bộ mà không phải dựng host riêng, IAM hay luồng phê duyệt. Tích hợp AI và quản trị enterprise mở rộng giá trị đó, không phải điều kiện để thấy nó.

### Hiện có và đích đến

- **Hiện có:** M2/M3 đã đóng trong phạm vi bằng chứng và profile đã xác minh, gồm Python nhúng với SQLite file-backed; đây không phải tuyên bố hỗ trợ PostgreSQL hay Databricks. [Binding hiện tại](../src/codology/actions/binding.py#L257-L276) kiểm tra tập ghi bắc cầu, yêu cầu các ghi dùng cùng một session và đòi capability giao dịch nguyên tử khi action yêu cầu. [Engine hiện tại](../src/codology/actions/engine.py#L547-L558) kiểm tra quyền trước replay, sau đó phân giải tham chiếu và kiểm tra phê duyệt trước commit đối với yêu cầu mới. [Host đọc nghiệp vụ hiện tại](../src/codology/host/business.py#L1-L16) kiểm tra session và chính sách đang hiệu lực trước khi đọc hoặc phân giải tham chiếu. Đây là các ranh giới đang có, không phải những kiểm tra có thể bỏ đi để đơn giản hóa khâu cài đặt.
- **Đích Developer Preview:** làm cho vòng trải nghiệm trên rõ ràng và dễ thử, bắt đầu cục bộ rồi dùng Databricks sớm để kiểm tra khả năng giữ nguyên ngữ nghĩa khi thay binding và adapter. Đây là hướng ưu tiên, không phải thông báo phát hành, cam kết hỗ trợ backend hay quyền mở pilot. [Kế hoạch triển khai và các cổng phê duyệt](PLAN.md#active-sprints) vẫn áp dụng: **M4 còn mở**, chờ owner duyệt OD-M4-05 dù E2E S38 đã xong; **M5 và M6 vẫn NO-GO**. Pilot, phát hành trên đúng candidate và production là các quyết định riêng.

### Ví dụ mục tiêu: bổ sung hàng trên Databricks

1. **Thử cục bộ trước.** Developer bind tồn kho và đơn hàng mẫu trong SQLite vào `Product`, `Warehouse` và `Supplier`, dùng function tính lượng cần nhập rồi chạy action tạo đơn thử. Kết quả phải đọc lại được từ dữ liệu. Nếu action điều chuyển hàng, core vẫn phải giữ bất biến không xuất quá tồn; khi gửi lại cùng yêu cầu, engine không được tạo thêm đơn hay báo thành công nếu ghi thất bại.
2. **Đổi binding để đọc trên Databricks.** Giữ mô hình và quy tắc bổ sung hàng, map chúng vào các bảng hiện có. [Unity Catalog](https://docs.databricks.com/aws/en/data-governance/unity-catalog/) tiếp tục phụ trách quyền truy cập tài sản dữ liệu, lineage và audit của nền tảng; Codology không dựng một catalog hay hệ grant dữ liệu song song. Trong [Databricks Apps](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth), service principal là danh tính của ứng dụng, chẳng hạn để chạy tác vụ nền; quyền của nó không phải quyền của người đang đăng nhập. Khi thao tác phải chạy theo quyền người dùng, ứng dụng dùng chế độ user authorization phù hợp; quyền truy cập bảng vẫn không tự cấp quyền đặt hàng.
3. **Bật ghi và tác động ngoài theo capability.** Host hoặc plugin kiểm tra ai được tạo đơn cho kho nào, áp dụng phê duyệt nếu cần và cung cấp kết nối được phép tới hệ thống mua hàng. Core giữ bất biến, ranh giới commit và hợp đồng retry; connector gửi đơn phải đáp ứng hợp đồng chống trùng hoặc đối soát tương ứng. Nếu Databricks adapter chỉ hỗ trợ đọc hoặc không đáp ứng cam kết ghi của action, action ghi không được bind; không âm thầm ghi sang backend khác, gọi ERP thay cho lần ghi không được hỗ trợ hay hạ mức bảo đảm. Một action gọi ERP chỉ thực hiện qua tích hợp được cấu hình và đúng quyền của action đó.

Plugin bảo mật và quản trị production là lựa chọn tích hợp theo môi trường, không phải điều kiện cho lần thử cục bộ đầu tiên. Không cài một provider cụ thể không có nghĩa là được bỏ qua kiểm tra quyền: nếu môi trường hoặc action yêu cầu quyền hay phê duyệt mà không có cơ chế đáp ứng, không thực thi action. Các ưu tiên dưới đây mô tả khả năng muốn đạt, không thay thế các cổng hiện hành trong [PLAN](PLAN.md).

## 2. Bốn tầng giá trị của Codology

| Cấp độ | Khả năng | Câu hỏi trả lời |
|---|---|---|
| **Data** | Table, column, record | Tôi có dữ liệu gì? |
| **Semantic** | Entity, relationship, metric | Dữ liệu này có ý nghĩa gì? |
| **Decision** | Function, rule, constraint, evaluation | Tôi nên làm gì? |
| **Operational** | Action, mutation, side effect | Tôi có thể thực hiện điều đó như thế nào? |

**Codology nên tập trung vào việc nối liền cả bốn cấp độ, đặc biệt là hai cấp cuối.**

Ví dụ, với một hệ thống quản lý tồn kho:

- **Data:** Có bảng inventory, orders, suppliers.
- **Semantic:** Có các business object Product, Warehouse, Supplier và quan hệ giữa chúng.
- **Decision:** Xác định sản phẩm nào có nguy cơ hết hàng, cần nhập bao nhiêu, chọn nhà cung cấp nào.
- **Operational:** Tạo purchase order, điều chuyển hàng, điều chỉnh kế hoạch nhập.

Developer không cần viết lại toàn bộ logic nghiệp vụ này khi chuyển từ PostgreSQL sang Databricks.

Đó là trải nghiệm mà Codology cần chứng minh được.

## 3. Phân định Core và Plugin

Cần phân biệt giữa cơ chế mở rộng và implementation cụ thể.

| Thành phần | Định vị đề xuất |
|---|---|
| Object, Property, Link, Interface | Core |
| Data binding, mapping | Core |
| Function, Decision, Action | Core |
| Business rules, invariants | Core |
| Execution semantics | Core |
| Adapter contracts | Core |
| Extension hooks | Core |
| Authentication | Plugin / Host |
| Authorization, RBAC, ABAC | Plugin |
| Approval workflow | Plugin |
| Audit, compliance | Plugin |
| Observability | Plugin |
| AI integration | Plugin / Consumer |
| PostgreSQL, Databricks | Adapter |

Developer có thể sử dụng Codology mà không cần thiết lập user, session, grant hay approval workflow.

Khi cần triển khai enterprise, họ có thể gắn thêm các plugin tương ứng.

Tuy nhiên, có hai thứ không nên đưa ra khỏi core:

- **Business invariant:** Ví dụ không thể xuất kho nhiều hơn số lượng hiện có. Đây là ngữ nghĩa nghiệp vụ, không phải authorization.
- **Execution integrity:** Không được âm thầm tạo hai đơn hàng do retry hoặc báo thành công khi mutation thất bại. Đây là tính đúng đắn của engine, không phải tính năng bảo mật.

> **Security implementation là optional. Khả năng tích hợp security phải được thiết kế sẵn. Business correctness là bắt buộc.**

Không phá bỏ những gì đã xây trong 40 sprint. Tách chúng thành các capability độc lập, để người dùng không phải trả chi phí về độ phức tạp cho những tính năng họ không cần.

## 4. Trọng tâm roadmap đề xuất

### P0 — Developer Experience

Một developer mới có thể cài Codology và trong vài phút:

- Định nghĩa ontology bằng Python.
- Bind ontology vào dữ liệu có sẵn.
- Truy vấn object và relationship.
- Viết một function hoặc decision.
- Thực thi một action.
- Quan sát thay đổi trên dữ liệu.

Không cần dựng host, IAM hay infrastructure riêng cho trải nghiệm đầu tiên.

### P1 — Data Platform Independence

Đây là phần cần đầu tư mạnh nhất.

- Mapping ontology vào schema hiện có, không bắt buộc thiết kế lại database.
- Hỗ trợ nhiều kiểu identity và relationship.
- Query pushdown xuống backend.
- Tách read capability khỏi write capability.
- Cho phép một ontology sử dụng nhiều nguồn dữ liệu.
- Có adapter SDK rõ ràng để bên thứ ba tự tích hợp.

Tối thiểu nên chứng minh trên ba nền tảng có đặc tính khác nhau:

| Backend | Giá trị chứng minh |
|---|---|
| SQLite | Embedded, local development |
| PostgreSQL | Operational database |
| Databricks | Enterprise data platform, lakehouse |

Đặc biệt, nên đưa **Databricks vào sớm**, thay vì hoàn thiện mọi thứ trên SQLite rồi mới tìm cách tổng quát hóa.

Databricks sẽ buộc chúng ta đối diện với những giả định kiến trúc có thể đang bị ràng buộc vào relational database, đặc biệt là transaction, latency, writeback và query execution.

Platform-agnostic không có nghĩa là mọi backend phải có capability giống nhau. Adapter cần công bố rõ những gì nó hỗ trợ.

### P2 — Rich Operational Ontology

Tập trung phát triển chiều sâu của ontology:

- Object types và interfaces.
- Derived properties.
- Relationship traversal.
- Object sets và composable queries.
- Functions trên object và object sets.
- Decision logic.
- Action composition.
- Action tác động lên external systems.
- Simulation hoặc preview kết quả trước khi thực thi.

Đây là những tính năng trực tiếp tạo ra lý do để developer chọn Codology thay vì tự viết service bằng Python và SQL.

### P3 — Extensibility

- Adapter SDK.
- Plugin architecture.
- Lifecycle hooks.
- Custom execution strategies.
- Security providers.
- AI tool exposure.
- Integration với hệ sinh thái Python.

### P4 — Enterprise Readiness

Lúc này mới quay lại những nội dung S39–S40 đang theo đuổi:

- Production security.
- Governance.
- Recovery.
- Compliance.
- Operational readiness.
- Enterprise pilot.

---

**North Star của Codology:**

> Write business semantics once. Operate across data platforms. Empower humans, applications, and AI.

Viết ngữ nghĩa nghiệp vụ một lần, vận hành trên nhiều nền tảng dữ liệu, phục vụ con người, ứng dụng và AI.