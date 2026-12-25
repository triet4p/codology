# Codology 1.0.0 — Định hướng phát triển

[Trang sản phẩm](../../README.md) · [Định hướng Developer Preview](../ROADMAP.md) · [Kế hoạch triển khai](../PLAN.md) · [Tài liệu dùng bản hiện hành](../dev/README.md)

**Trạng thái: định hướng sản phẩm từ Developer Preview 0.1.0 tới 1.0.0.** Tài liệu này ghi lại điều Codology cần làm được, lý do chọn phạm vi đó và cách kiểm chứng. Đây không phải thông báo đã phát hành 1.0, lịch triển khai hay cam kết hỗ trợ mọi backend. Việc đưa một mục vào đây không tự mở sprint, pilot hoặc quyền phát hành.

Trong bộ tài liệu này, **mục tiêu 1.0** là kết quả cần đạt; **đề xuất** là phương án thiết kế còn có thể thay đổi; **minh họa** không phải cú pháp ổn định. Tên package, định dạng byte cuối cùng và giao diện lệnh cụ thể chưa được đóng băng. Các tính năng đang dùng được tra theo [profile hiện hành](../dev/profile-compatibility.md), không suy từ roadmap.

### Tài liệu chuyên sâu

| Khi cần trả lời câu hỏi | Đọc |
|---|---|
| Vì sao cần IR riêng? Mô hình phải giữ được gì, kể cả hành vi và quyền? | [Từ khai báo Python đến hợp đồng IR](semantic-model-and-ir.md) |
| Làm thế nào để một giá trị giữ nguyên nghĩa qua ba ngôn ngữ? | [Hệ kiểu, dữ liệu JSON và kiểm tra hợp lệ](types-and-validation.md) |
| Một nhóm Rust hoặc TypeScript nhận gì, build và chạy thế nào khi không có Python? | [Code generation, Native SDK và công cụ](native-consumption.md) |
| Ai chịu tác động khi ontology thay đổi? Khi nào cần migration? | [Tiến hóa mô hình và tương thích](evolution-and-migration.md) |
| Dựa vào bằng chứng nào để gọi sản phẩm là 1.0? | [Replenishment và nghiệm thu liên ngôn ngữ](conformance-and-release.md) |

## 1. Product Vision — Tầm nhìn sản phẩm

### 1.1. Định vị mới

Từ *A Python framework for Ontology-as-Code* đến:

> A framework for authoring, validating, compiling and executing versioned business ontologies.

Một nhóm nghiệp vụ định nghĩa sản phẩm, tồn kho, nhà cung cấp và hợp đồng đặt hàng một lần. Ứng dụng Rust có thể đọc số liệu, giao diện TypeScript có thể khám phá các quan hệ, còn host Python có thể thực thi hành động đặt hàng. Ba bên không cần tự diễn giải lại kiểu dữ liệu, phiên bản hay điều kiện bắt buộc của cùng một trường.

### 1.2. Triết lý thiết kế

- **Python-first, not Python-only.** Giữ trải nghiệm viết mô hình bằng Python; không buộc người dùng cuối cài Python để đọc mô hình.
- **Define once, consume everywhere.** Định nghĩa nghiệp vụ là nguồn chuẩn. Mã sinh và tài liệu là đầu ra có thể tạo lại, không phải các bản khai báo thứ hai.
- **Language-neutral ontology, native consumption.** Hợp đồng không phụ thuộc ngôn ngữ; cách dùng trong từng ngôn ngữ phải phù hợp với hệ sinh thái đó.
- Tách mô hình khỏi thực thi. Dùng kiểu dữ liệu hay metadata không đồng nghĩa phải cài engine, cấu hình database hoặc trao quyền ghi.

### 1.3. Giá trị cần tạo ra

Giảm khai báo trùng lặp, phát hiện sai lệch ngay khi phát triển, giữ được dữ liệu lịch sử và dùng cùng hợp đồng cho ứng dụng, automation lẫn AI agent. Thành công không chỉ là sinh được code: khi một quan hệ đổi đích, nhóm phát triển phải biết consumer nào bị ảnh hưởng trước khi phát hành.

## 2. Product Architecture — Kiến trúc tổng thể

```mermaid
flowchart TD
    A[Python Ontology Authoring] --> B[Load và Link]
    B --> C[Mô hình ngữ nghĩa đã kiểm tra]
    C --> D[Ontology Compiler]
    C --> E[Embedded Python Engine]
    D --> F[Portable Ontology IR]
    F --> G[Code Generation]
    F --> H[Đọc metadata bằng Native SDK]
    F --> I[Validation và Conformance]
    F --> J[Semantic Diff và Migration]
    G --> K[Ứng dụng Rust và TypeScript]
    H --> K
    E --> L[Đọc và thực thi có quản trị]
    L --> M[Hạ tầng do host cung cấp]
```

### 2.1. Hai trụ cột sản phẩm

| Ontology Compiler | Execution Runtime |
|---|---|
| Kiểm tra khai báo và phân tích ngữ nghĩa | Đọc dữ liệu theo quyền, tenant và phạm vi |
| Xuất IR và sinh mã nguồn | Gọi Function, thực thi Action và Action con |
| Mô tả ràng buộc, dependency và hợp đồng hành vi | Kiểm tra quyền hiện tại, phê duyệt và điều kiện nghiệp vụ |
| So sánh phiên bản, hỗ trợ nâng cấp consumer | Transaction, replay, audit, phục hồi và outbox |
| Chia sẻ mô hình qua nhiều ngôn ngữ | Tích hợp với hạ tầng mà host sở hữu |

### 2.2. Nguyên tắc kiến trúc

Hai nhánh dùng chung mô hình đã kiểm tra. Không buộc Python engine phải đọc ngược JSON mới được chạy và không buộc compiler khởi động engine mới xuất được IR. Tận dụng Load, Link và các hợp đồng hiện có thay vì viết lại framework. Phân tách trách nhiệm trước; không mặc định phải tách repository hoặc distribution.

## 3. Integration Levels — Các mức độ sử dụng

| Mức | Người dùng lấy gì từ Codology? | Python khi chạy ứng dụng đích |
|---|---|---|
| L1 — Modeling | Khai báo và kiểm tra domain trong quá trình phát triển | Không cần |
| L2 — Code Generation | Kiểu bản địa, schema, codec và validator đã sinh | Không cần |
| L3 — Runtime Metadata | Đọc IR động để khám phá mô hình, field, quan hệ và hợp đồng | Không cần |
| L4 — Runtime Execution | Query, Function, Action, policy và transaction của engine Python | Cần tại nơi chạy engine |

L2 và L3 bổ sung cho nhau: ứng dụng có thể dùng kiểu sinh sẵn cho nghiệp vụ ổn định và đọc metadata động cho trình duyệt dữ liệu. Mục tiêu 1.0 là hoàn thiện L1–L3 cho consumer đa ngôn ngữ, đồng thời ổn định L4 trên Python. Không bắt buộc đi qua cả bốn mức.

## 4. Python-first Authoring — Ngôn ngữ khai báo gốc

### 4.1. Vai trò của Python

Python là nguồn chuẩn để viết ontology, ngôn ngữ triển khai compiler gốc, môi trường kiểm thử mô hình và implementation tham chiếu cho execution engine. Không lấy IR hoặc mã Rust/TypeScript sinh ra làm nguồn chỉnh sửa song song.

### 4.2. Vì sao giữ Python?

Developer có thể dùng class, type annotation, IDE, kiểm tra kiểu và thư viện quen thuộc để khai báo và thử nghiệm. Điều này hữu ích cho cả developer ứng dụng, data engineer và AI engineer. Không cần học thêm DSL chỉ để mô tả một `Product` hay khai báo một `Action`.

### 4.3. Phạm vi khai báo

- Cấu trúc: `ObjectType`, `Value`, field, constraint và `Link`.
- Hợp đồng và tổ chức: `Interface`, `implements`, `Composition`, `Module`, exports.
- Hành vi: `Function`, `Action`, `Effect`, `Approval`, quyền cần có và phụ thuộc đã khai báo.
- Danh tính: identity, version, owner và các đích tham chiếu đã phân giải.

Tham khảo [cú pháp khai báo hiện tại](../dev/declarations.md). Không dùng tên class Python thay cho identity nghiệp vụ.

## 5. Portable Ontology IR — Hợp đồng trao đổi

### 5.1. Mục tiêu

IR (*Intermediate Representation*) biểu diễn ontology đã được kiểm tra để một công cụ không hiểu class, annotation hay cơ chế import Python vẫn có thể trả lời: đối tượng này có trường gì, trỏ tới phiên bản nào, hành động nào nhận nó và yêu cầu những quyền gì?

### 5.2. Đặc tính bắt buộc

- Độc lập ngôn ngữ, máy đọc được, version định dạng riêng. JSON là định dạng trao đổi được chọn cho hướng thiết kế này.
- Cùng nội dung ngữ nghĩa và quy tắc chuẩn hóa phải cho đầu ra xác định.
- Giữ identity, version, owner, visibility, metadata và tham chiếu chính xác. Không tra `latest` để lấp phần còn thiếu.
- Không mang mã Python thực thi. Không cần Python runtime để đọc, kiểm tra và khám phá.
- Có thể so sánh tương thích. Không bỏ qua âm thầm phần mà công cụ không hiểu.

### 5.3. Độ bao phủ

IR 1.0 phải mô tả **toàn bộ cấu trúc công khai của mô hình**, gồm cấu trúc dữ liệu, field, quan hệ, biên module, dependency, hợp đồng Action/Function, Effect, Approval và metadata quản trị. Bao phủ mô tả không có nghĩa là dịch thân handler hoặc chuyển quyền thực thi cho consumer.

### 5.4. Phân biệt các biểu diễn

| Thành phần | Trách nhiệm |
|---|---|
| Linked model | Mô hình Python có tham chiếu đã được kiểm tra |
| Snapshot | Góc nhìn bất biến, tách khỏi class tác giả, tra cứu theo phiên bản |
| Manifest | Ghim revision và dependency cần cho một lần thực thi |
| Artifact | Đơn vị đóng gói, phân phối và xác minh nguồn gốc |
| Portable IR | Hợp đồng công khai để trao đổi ngữ nghĩa giữa các ngôn ngữ |

Không công bố bản dump của `Snapshot` làm IR. [Thiết kế mô hình và IR](semantic-model-and-ir.md) phân tích cụ thể vì sao thiếu thông tin và cách tránh hai nguồn sự thật.

## 6. Cross-language Type System — Hệ kiểu đa ngôn ngữ

### 6.1. Phạm vi kiểu

Định hướng bao gồm chuỗi, boolean, số nguyên có miền xác định, Decimal, Money, Date, UTC Instant, Duration, enum, value object, tham chiếu có kiểu và collection. Cần phân biệt kiểu đã có trong Python với các dạng đề xuất bổ sung; danh sách này không xác nhận mọi kiểu đều có API hôm nay.

### 6.2. Ánh xạ minh họa

| Kiểu logic | Python | Rust | TypeScript |
|---|---|---|---|
| String | `str` | `String` | `string` |
| Boolean | `bool` | `bool` | `boolean` |
| Int64 | `int` kiểm miền | `i64` | `bigint` |
| Decimal | `Decimal` | Kiểu thập phân chính xác | Kiểu thập phân chính xác |
| Instant | `datetime` có múi giờ | Kiểu thời điểm UTC | Kiểu thời gian hoặc chuỗi UTC đã kiểm |
| Reference | `ObjectRef[T]` | `ObjectRef<T>` | `ObjectRef<T>` |

Đây là ánh xạ ngữ nghĩa, không chốt thư viện hay biến một ref trên wire thành handle có quyền.

### 6.3. Wire semantics — Ý nghĩa khi truyền dữ liệu

Int64 và Decimal dùng chuỗi thập phân chuẩn trên JSON. Thời điểm chuẩn hóa về UTC. Không ép kiểu làm thay đổi giá trị. Tách ba trạng thái **vắng mặt**, **có mặt với `null`**, **có mặt với giá trị**. Không coi `0`, `false` hay chuỗi rỗng là vắng mặt.

### 6.4. Điều kiện đúng

Một giá trị đi qua Python, Rust và TypeScript rồi trở về phải giữ nguyên nghĩa. [Hệ kiểu và validation](types-and-validation.md) nêu các phản ví dụ về mất chính xác, đơn vị và trường tùy chọn.

## 7. Code Generation — Sinh mã nguồn

### 7.1. Đầu ra mục tiêu

Rust và TypeScript là hai ngôn ngữ bắt buộc trước 1.0. JSON Schema là đầu ra độc lập cho công cụ ngoài hai SDK.

### 7.2. Phần cần sinh

Sinh entity, value type, typed reference, mô tả quan hệ, constraint, codec đọc/ghi, validator lúc chạy và schema. Khi có hai phiên bản, công cụ hỗ trợ sinh **khung** migration cho cả Rust và TypeScript.

### 7.3. Phần không tự sinh

Không sinh workflow, logic nghiệp vụ phức tạp, kiến trúc ứng dụng, tương tác UI, storage implementation, chính sách cấp quyền hoặc phiên bản thực thi của Python handler.

### 7.4. Trải nghiệm mong muốn

Mã sinh phải dùng được với compiler, IDE và hệ thống build bản địa. Developer viết logic riêng ngoài vùng mã sinh, có thể sinh lại mà không mất phần tự viết. Khi đổi tên để tránh từ khóa của ngôn ngữ đích, tên trên wire và identity nghiệp vụ không được đổi theo.

## 8. Native SDK — Sử dụng bản địa

### 8.1. Vai trò

Python cung cấp implementation gốc. Rust và TypeScript cần thư viện bản địa để ứng dụng đọc IR, dùng kiểu sinh sẵn và kiểm tra dữ liệu mà không gọi Python ngầm.

### 8.2. Ma trận năng lực mục tiêu

| Năng lực | Python | Rust | TypeScript |
|---|:---:|:---:|:---:|
| Khai báo và compile ontology gốc | Có | — | — |
| Đọc IR và khám phá metadata | Có | Có | Có |
| Kiểu domain và tham chiếu có kiểu | Có | Có | Có |
| Kiểm tra dữ liệu, đọc và ghi JSON | Có | Có | Có |
| Khám phá quan hệ và hợp đồng hành vi | Có | Có | Có |
| Kiểm tra định dạng và phiên bản hỗ trợ | Có | Có | Có |
| Thực thi nghiệp vụ bằng Codology Engine | Có | — | — |

Khả năng nhận biết phiên bản hỗ trợ không đồng nghĩa mỗi SDK phải tự triển khai lại toàn bộ công cụ semantic diff.

### 8.3. Phân phối dự kiến

Python qua PyPI; Rust có thể qua crates.io; TypeScript có thể qua npm. Tên package, cách chia thư viện với mã sinh, ma trận nền tảng và chính sách xuất bản của hai SDK mới chưa chốt.

### 8.4. Giới hạn

**Native SDK không đồng nghĩa native execution engine.** SDK biết `Action` cần tham số và permission nào. Nó không biết người dùng hiện tại có quyền đó hay đơn hàng còn được phép thay đổi hay không.

## 9. Python-free Consumption — Không cần Python tại ứng dụng đích

### 9.1. Ba cách dùng

1. Dùng mã sinh sẵn như một thư viện domain, không cần nạp IR động.
2. Dùng SDK cho codec, validation và typed reference.
3. Đọc IR lúc chạy để tạo data explorer, metadata cho UI, tài liệu, công cụ nhập dữ liệu hoặc catalog cho AI.

### 9.2. Vòng đời

| Công việc | Có bắt buộc Python? |
|---|---|
| Viết và compile khai báo bằng công cụ gốc | Có, tại môi trường tác giả hoặc CI |
| Phát triển consumer từ gói domain đã sinh hoặc đọc IR bằng SDK | Không |
| Build ứng dụng từ đầu ra bản địa đã cấp đủ dependency | Không |
| Chạy và phân phối consumer L2/L3 | Không |
| Chạy engine Python L4 | Có, tại host thực thi |

Chỉ có IR không tự bảo đảm sinh lại mã mà không dùng Python. Nhóm muốn build thuần Rust/TypeScript cần nhận sẵn mã sinh hoặc dùng bộ đọc động. Xem [các cách tích hợp](native-consumption.md).

### 9.3. Kỳ vọng trải nghiệm

Một ứng dụng Rust có thể nhúng IR hoặc chỉ liên kết mã đã sinh. Một ứng dụng TypeScript có thể kiểm tra JSON không tin cậy trước khi sử dụng. Hai ứng dụng không phải đóng gói interpreter, chạy subprocess hay phụ thuộc một dịch vụ Python để hoàn thành L2/L3.

## 10. Business Behavior — Hành vi nghiệp vụ

### 10.1. Hướng A: hợp đồng chung, hành vi bản địa

**Lựa chọn 1.0 cho consumer ngoài Python.** IR mô tả dữ liệu và chữ ký hành vi. Ứng dụng tự cài đặt nghiệp vụ bản địa khi cần và tự chịu trách nhiệm về tính đúng đắn của phần đó. Dùng cùng cấu trúc không chứng minh hai implementation có hành vi tương đương.

### 10.2. Hướng B: hành vi khai báo có thể chuyển nền tảng

Nghiên cứu biểu thức, điều kiện tiên quyết, quy tắc và chuyển trạng thái có ngữ nghĩa xác định. Chỉ tiến tới thực thi khi có đặc tả, version, cách từ chối biểu thức chưa hiểu và bộ đối chứng riêng. Không phải điều kiện 1.0.

### 10.3. Hướng C: dùng engine Python

Tiếp tục ổn định đọc có quản trị, Function, Action, transaction, authorization, approval, idempotency, audit, recovery, outbox và effects. Host cung cấp chính sách và hạ tầng. Không bắt buộc mở giao thức điều khiển engine từ xa hoặc port engine để tiêu thụ ontology.

## 11. Schema Evolution & Compatibility — Tiến hóa và tương thích

### 11.1. Các trục phiên bản

Phân biệt phiên bản framework, definition, định dạng IR, SDK, mã sinh, dữ liệu/schema và binding/codec. Một lần build mới không tự nâng version của definition, cũng không thay revision mà một execution đang chờ đã ghim.

### 11.2. Chính sách

Trong cùng major của hợp đồng đã công bố, consumer mới phải đọc được dữ liệu cũ thuộc phạm vi hỗ trợ. Đánh giá riêng chiều ngược, khả năng biên dịch lại mã ứng dụng và thay đổi ý nghĩa. Không tự chuyển đích ref, chọn `latest` hay hạ phiên bản để vượt lỗi.

### 11.3. Semantic diff

Chỉ ra field thêm/xóa, thay đổi kiểu, required/nullable, unit, đích và cardinality của Link, interface, thành viên composition, exports, Action/Function contract và consumer chịu ảnh hưởng trong đồ thị đã biết. Báo rõ phần không suy ra được, đặc biệt là thay đổi trong handler, dữ liệu thực và consumer chưa đăng ký.

### 11.4. Migration

Sinh khung chuyển đổi cho Rust và TypeScript. Developer xác nhận ý nghĩa, bổ sung quy tắc và kiểm thử trước khi áp dụng. Không tự đoán rename, tự gán mặc định hoặc tự chạy migration. Xem [ma trận tương thích và ví dụ nâng cấp](evolution-and-migration.md).

## 12. Validation & Cross-language Conformance

### 12.1. Các lớp kiểm tra

Tách kiểm tra khai báo, IR, kiểu sinh ra, giá trị lúc chạy, phần JSON Schema mô tả được và bộ kiểm tra bổ sung. Việc code compile được không chứng minh dữ liệu từ mạng là hợp lệ.

### 12.2. Standalone validator

Cần một CLI bản địa nhận IR và dữ liệu, chạy độc lập với Python lẫn SDK của ứng dụng. Công cụ phải kiểm được cả constraint portable nằm ngoài khả năng của JSON Schema và dùng được trong CI. Một ref đúng hình dạng vẫn có thể trỏ tới bản ghi đã bị xóa.

### 12.3. Kết quả mục tiêu trên cùng fixture

| Ca | Python | Rust | TypeScript |
|---|---|---|---|
| Entity hợp lệ | Nhận | Nhận | Nhận |
| Thiếu field bắt buộc | Từ chối | Từ chối | Từ chối |
| `null` ở field nullable | Nhận | Nhận | Nhận |
| Giá trị ngoài enum đóng | Từ chối | Từ chối | Từ chối |
| Decimal trong miền đã công bố | Chính xác | Chính xác | Chính xác |
| Phiên bản không hỗ trợ | Từ chối | Từ chối | Từ chối |
| Ref sai cấu trúc hoặc sai kiểu đích | Từ chối | Từ chối | Từ chối |

Đây là kết quả **cần chứng minh**, không phải kết quả test đã chạy. Kiểm tra sự tồn tại, quyền và trạng thái nghiệp vụ thuộc runtime có thẩm quyền.

## 13. Developer Experience — Trải nghiệm phát triển

### 13.1. API Python công khai

Cần có đường dùng bằng thư viện cho authoring, validation, compilation, export, diff, generation và introspection bên cạnh API thực thi. Không ép người dùng API Python phân tích output dành cho người đọc của CLI.

### 13.2. CLI dự kiến

Các lệnh dưới đây minh họa trải nghiệm đích, **không phải lệnh của 0.1.0**. Lệnh kiểm dữ liệu minh họa chức năng standalone; chưa chốt tên binary hay cách đóng gói chung với compiler.

```bash
codology check
codology export --format ir
codology generate --target rust
codology generate --target typescript
codology generate --target json-schema
codology diff old.json new.json
codology validate --ontology ontology.json data.json
```

### 13.3. Công cụ cho người và CI

Chẩn đoán phải chỉ ra vị trí, đối tượng và nguyên nhân; có kết quả máy đọc được và mã thoát ổn định. CI cần phát hiện mã sinh lỗi thời, đầu ra không xác định và thay đổi vi phạm chính sách tương thích mà không dựa vào tìm chuỗi trong log.

## 14. Reference Implementation — Domain kiểm chứng

Dùng [Replenishment](../dev/replenishment-quickstart.md) trong repo làm bài toán chung. Không đặt lịch phát hành phụ thuộc một dự án ngoài. Ba câu hỏi dưới đây được kiểm chứng trên **cùng mô hình, dữ liệu và pipeline**, không chờ hoàn tất toàn bộ compiler mới thử consumer đầu tiên.

### 14.1. Semantic completeness

Theo dấu mỗi cấu trúc từ khai báo đến IR và bộ đọc của cả hai SDK. Dùng thêm ca chuyên biệt cho phần domain chưa có. Phải phát hiện thiếu metadata, sai owner, sai dependency hoặc sai revision.

### 14.2. Cross-language usability

Sinh mã, build hai ứng dụng, đọc metadata động và trao đổi dữ liệu trong môi trường không có Python. Kiểm tra cả trường hợp sai để chứng minh consumer thực sự dùng quy tắc từ ontology.

### 14.3. Schema evolution

Giữ dữ liệu và consumer cũ; thêm field tùy chọn rồi thử một thay đổi phá vỡ hợp đồng. Đối chiếu kết quả diff với hành vi thật, sinh khung migration và kiểm tra dữ liệu sau khi developer hoàn tất ánh xạ. [Kịch bản nghiệm thu](conformance-and-release.md) mô tả phép thử và giới hạn của từng kết quả.

## 15. Non-goals — Những gì không bắt buộc cho 1.0

- Viết lại core bằng Rust, thay Python làm ngôn ngữ gốc hoặc tạo DSL thay Python.
- Xây engine Rust/TypeScript đầy đủ, dịch handler hay thực thi hành vi portable tùy ý.
- Sinh toàn bộ ứng dụng, UI, ORM, storage hoặc workflow từ ontology.
- Tự động triển khai migration hoặc thay thế IAM, database và hạ tầng vận hành của host.
- Mặc định mọi adapter hay plugin đều đạt mức hỗ trợ của Python/SQLite chỉ vì dùng chung ontology.

## 16. Release Criteria — Điều kiện hướng tới 1.0.0

1. Công bố API khai báo, API compiler và CLI ổn định cùng phạm vi tương thích 1.x.
2. Xác lập API runtime Python và profile SQLite cốt lõi ổn định, có bằng chứng cho biên đọc, ghi và kiểm soát quyền.
3. Công bố đặc tả IR có version độc lập, biểu diễn đầy đủ cấu trúc công khai, có cách kiểm độ đầy đủ và tính xác định.
4. Cả Rust và TypeScript có mã sinh, SDK đọc IR, codec và validator dùng được không cần Python.
5. Phát hành được JSON Schema và validator bản địa độc lập cho phần kiểm tra portable còn lại.
6. Chứng minh tính nhất quán liên ngôn ngữ bằng fixture chung, gồm cả ca âm và đọc–ghi không mất nghĩa.
7. Có semantic diff, kiểm chính sách tương thích và sinh khung migration cho hai ngôn ngữ.
8. Hoàn thành hành trình Replenishment xuyên suốt, hướng dẫn developer tái lập được từ đầu ra đóng gói và công bố giới hạn hỗ trợ.

Mỗi điều kiện cần bằng chứng theo đúng phiên bản và phạm vi. Chi tiết tại [ma trận nghiệm thu](conformance-and-release.md). Đạt các điều kiện kỹ thuật không tự thay thế quyết định phát hành.

## 17. Long-term Vision — Sau 1.0

Những hướng có thể nghiên cứu, chưa phải cam kết: hành vi nghiệp vụ khai báo có thể thực thi trên nhiều nền tảng; engine bản địa; SDK cho Go, Java, C#, Kotlin; WebAssembly; registry và hệ sinh thái package ontology; trình duyệt mô hình trực quan; IDE và language server; khám phá ontology cho AI; tự động tạo tài liệu.

Ưu tiên từng hướng dựa trên nhu cầu consumer thực tế. Ví dụ, nhu cầu đọc quan hệ trên trình duyệt trước hết là bài toán SDK và metadata, chưa đủ lý do để xây engine giao dịch trong trình duyệt.

## 18. Tổng kết định hướng

> **Python-first authoring. Language-neutral semantics. Native consumption. Governed execution.**

Codology hướng tới một **Ontology Compiler & Runtime Platform**. Python là ngôn ngữ gốc; ontology là nguồn ngữ nghĩa thống nhất; IR là hợp đồng trao đổi; compiler đưa hợp đồng sang hệ sinh thái khác; SDK giúp ứng dụng sử dụng hợp đồng; engine thực thi nghiệp vụ trong phạm vi host cho phép.

Nếu một nhóm Rust thay đổi cách build mà vẫn đọc được đúng dữ liệu, một nhóm TypeScript nhận biết được field mới mà không chép lại schema, và host Python vẫn kiểm soát được ai được đặt hàng, ba nhánh đã phục vụ cùng một mục tiêu mà không buộc nhau dùng chung runtime.
