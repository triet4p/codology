# Value — Minimal Value Without Lifecycle, Exactness, Units and Codecs (C08)

*Đề xuất cho S7-T13, **chưa được owner duyệt và không tạo bằng chứng runtime mới**. Tài liệu chốt hình dạng `Value` tối thiểu không vòng đời, tách declaration `Value` khỏi kiểu runtime cụ thể, quy định validation/equality/units/exactness và phạm vi codec; mô tả bằng chứng Static/Local hiện có, hợp đồng đề xuất cho S9 và các lựa chọn riêng của owner cho generic codec/conversion/FX. Mọi fixture ở §4 là đặc tả sẽ chạy, không phải kết quả đã chạy. Sprint 7 chỉ sản xuất hợp đồng và phương án kiểm chứng ([plan](../../sprint-plans/sprint-7.md)).*

## 1. Cách đọc, phạm vi và non-claims

<a id="axes"></a>

### 1.1 Năm nhãn và bốn nguyên tắc

| Nhãn | Nghĩa ở đây | Không được suy ra |
| --- | --- | --- |
| **Static** | Hành vi đọc được từ khai báo, class hoặc source hiện có | Đã chạy đúng trên dữ liệu thật |
| **Local** | Test/source cụ thể trên một host + SQLite, gọi hàm trong cùng process | Đúng trên backend, codec public hay kiểu khác |
| **Chưa chứng minh** | Không có bằng chứng tương ứng trong hồ sơ đối chiếu | Không thể làm, đã bị owner loại hay là non-goal |
| **Đề xuất** | Hợp đồng định chốt cho S9, kèm fixture sẽ chạy | Đã được owner duyệt hoặc đã có runtime PASS |
| **Lựa chọn owner** | `T13-D*` chờ quyết định, có trigger và hệ quả riêng | Tài liệu tự chọn công nghệ, định dạng hay ngưỡng số |

Bốn nguyên tắc khi đọc §2–§5:

1. **Declaration không phải runtime value.** [`Value`](../../../src/codology/declarations/primitives.py#L190-L203) là bản đồ annotation đóng băng, không phải instance, không phải kiểu dữ liệu đã resolve và không phải cột bảng. `Money(Value)` trong test/example là *tên* kiểu trong annotation, không phải class được engine dựng value hay kiểm `isinstance` lúc chạy.
2. **Kiểu runtime cụ thể là một bề mặt khác.** `MinorMoney(currency, minor)` là kiểu Python có validation và bằng chứng Local riêng; nó không kế thừa `Value`, không có `identity`/`version`, và không tự đại diện cho mọi `Value` đã khai báo.
3. **Codec nội bộ không phải public wire.** Ba cơ chế mã hóa hiện có (adapter, ledger/outbox, cursor) là tiến trình nội bộ; không có schema wire, version codec hay cam kết tương thích consumer ngoài tiến trình. Không suy ra codec public từ chúng.
4. **Đề xuất không phải approval.** Tập type tối thiểu ở §3 là hợp đồng proposed cho P0; FX, generic conversion và wire value vẫn là lựa chọn riêng ở §5. Không dùng lựa chọn chưa duyệt để đánh fail task khác hay đổi status plan.

### 1.2 Phạm vi C08 và phần giao task khác

**Trong phạm vi:** `Value` không lifecycle; tập runtime tối thiểu; validation/equality/units/exactness; encode/decode qua adapter; fixture round-trip, so sánh đúng, reject sai đơn vị/precision/type; tách quyết định generic codec/conversion/FX.

| Concern | Chủ sở hữu | Ràng buộc từ C08 |
| --- | --- | --- |
| Property, annotation tĩnh, field policy | C02 / S7-T9, [property model](property-metadata-model.md) | `properties` là annotation thô; unit/description/sensitivity chưa enforce. C08 không tự cấp nghĩa cho annotation |
| Hình dạng Object đã resolve, `values` public | C01 / S7-T8, [object model](object-model.md) | `QueryRow.values` hiện trả giá trị thô theo tên cột; typed decode là hợp đồng chung C01/C08/C12, không đổi shape handle ở S7 |
| Definition identity/version và semantic diff | C03/C11 / S7-T10, S7-T19 | `Value` có thể không có identity; khi có thì vẫn tường minh, không suy từ class |
| Ref, wire ref và seal | C07 / S7-T12, [object ref](object-ref.md) | Codec value của C08 khác codec ref; wire ref nếu có không chứa payload value |
| Adapter đối chứng, mapping vật lý | C12 / S7-T2, S7-T18, [adapter contrast](adapter-contrast.md) | Cùng kiểu/logic value trên SQLite và backend đối chứng; khác schema/cột không đổi semantics |
| Error envelope, redaction, version public | T3-D6/T4-D5/T12-D3 | Mã lỗi value-level chưa chốt; không tự tuyên bố redaction đầy đủ |

### 1.3 Non-claims

- Không sửa `src/`, `tests/`, `examples/`, `pyproject.toml` hay hành vi runtime trong Sprint 7; không thêm codec, serializer, kiểu hay dependency mới.
- Không fixture nào được chạy mới. Cột **Local** trích test/source đã có; cột **Đề xuất S9** là kết quả phải thu sau này.
- Không tuyên bố property type đã validate theo annotation, value đã decode thành kiểu có kiểu ở cửa đọc, FX/conversion được hỗ trợ, hay codec value public/wire tồn tại.
- Không đánh PASS cho C08, F01/F03/F10, runtime, production hay release; không thay thế quyết định owner hay status của [sprint plan](../../sprint-plans/sprint-7.md).

## 2. Hiện trạng runtime — bằng chứng Static/Local

<a id="current-runtime"></a>

### 2.1 `Value` là declaration cấu trúc, không có vòng đời

[`Declaration._freeze`](../../../src/codology/declarations/primitives.py#L90-L108) lấy annotation viết nguyên văn qua `raw_annotations`, lọc các tên trong `DECLARATION_FIELDS`, đóng vào `MappingProxyType` rồi khóa class. [`Value`](../../../src/codology/declarations/primitives.py#L190-L203) kế thừa cơ chế đó với `require_identity=False`: `identity`/`version` là tùy chọn, khi có vẫn phải tường minh và không suy từ tên class. `Value` không có `keyType`, `links`, canonical key, state revision, grant hay resolve/invoke.

| Hình dạng hôm nay | Bằng chứng | Điều chưa có |
| --- | --- | --- |
| `Money(Value)` với `amount: Decimal`, `currency: str` cho `Money.properties == {"amount": "Decimal", "currency": "str"}` | Static/Local: [primitives.py:190–203](../../../src/codology/declarations/primitives.py#L190-L203), [test_declarations.py:20–22,61–68](../../../tests/test_declarations.py#L61-L68) | Resolve annotation thành kiểu runtime, descriptor hay validator |
| Tham chiếu `result`/`payload` phải là `Value` (hoặc forward name) ở pha Link | Static/Local: [linking.py:236](../../../src/codology/linking.py#L236), [behavior.py:93–99](../../../src/codology/declarations/behavior.py#L93-L99) | Ứng xử với value không khai báo kiểu field cụ thể |
| Value không identity được dùng làm kiểu property trong module; export bỏ qua kiểm khi `identity is None` | Static: [linking.py:417–420](../../../src/codology/linking.py#L417-L420) | Cơ chế đặt tên/export cho value cần dùng ở module khác |
| Param `amount: Money` cho cạnh reference là `None` — structural Value không phải identity | Static/Local: [test_linking.py:124–129](../../../tests/test_linking.py#L124-L129) | Ánh xạ giữa tên `Money` và kiểu runtime mang unit |

Hệ quả: `Money(Value)` và `MinorMoney` sống ở hai lớp. Không có bước nào trong load/link/query/invoke dựng instance của `Money(Value)` để chứa giá trị; `Money` chỉ là tên trong `properties` và là kind hợp lệ cho `result`/`payload`.

### 2.2 Kiểu runtime thực sự đi qua cửa query/write/effect

| Kiểu | Cửa đi qua | Bằng chứng | Giới hạn |
| --- | --- | --- | --- |
| `str`, `int`, `None` | Predicate (`_is_scalar`), write/condition (`_encode`), order value | [query.py:344–347](../../../src/codology/query.py#L344-L347), [adapter.py:220–234](../../../src/codology/adapter.py#L220-L234) | Kiểu của *giá trị predicate/write*, không phải kiểu property đã khai; `bool` bị loại |
| `MinorMoney(currency, minor)` | Predicate exact, guarded write, ledger payload, effect snapshot | [money.py:11–47](../../../src/codology/money.py#L11-L47), [adapter.py:220–234](../../../src/codology/adapter.py#L220-L234), [ledger.py:107–126](../../../src/codology/ledger.py#L107-L126) | Chỉ currency pinned trong binding; không có FX hay đổi đơn vị |
| `bytes` | Chỉ write `_encode` chấp nhận | [adapter.py:229–234](../../../src/codology/adapter.py#L229-L234) | Bị `_is_scalar` và `_canonical` của cursor loại — không nhất quán, không coi là hỗ trợ đọc |
| `bool` | Bị chặn ở predicate, `MinorMoney.minor` và `_encode` | [query.py:344–347](../../../src/codology/query.py#L344-L347), [money.py:18–23](../../../src/codology/money.py#L18-L23) | Không được âm thầm coi là `int` |
| `Value` payload | `payload_of` tạo object theo đúng tập field; `_snapshot` canonicalize từng field | [outbox.py:187–219](../../../src/codology/outbox.py#L187-L219), [test_outbox.py:382–396](../../../tests/test_outbox.py#L382-L396) | Là typed snapshot, không phải object sống; field lạ/thiếu/không bền bị từ chối |

`QueryRow.values` hiện lấy nguyên record SQLite theo tên cột vật lý ([adapter.py:769–777](../../../src/codology/adapter.py#L769-L777)); cột chứa text `"40000"` ở cột tiền vẫn đi vào values nguyên văn. Đây là gap đã biết, không phải hành vi an toàn ([property model §2.2](property-metadata-model.md#22-cái-đang-được-kiểm-ở-cửa-querywrite--và-cái-không-được-kiểm)).

### 2.3 Validation và exactness hiện có

- `MinorMoney.__post_init__` yêu cầu `currency` là text không rỗng và `minor` là `int` không phải `bool`; frozenset dataclass nên value bất biến ([money.py:11–23](../../../src/codology/money.py#L11-L23)).
- `MinorMoney.from_decimal` chỉ nhận `Decimal` finite, từ chối `float` và scale gây mất độ chính xác; `exponent` là int không âm ([money.py:28–47](../../../src/codology/money.py#L28-L47)). Bằng chứng Local: `Decimal("12.34")/exponent=2 → 1234`, `Decimal("12.345")/exponent=2 → ValueError`, `0.1 → TypeError` ([test_transaction.py:472–477](../../../tests/test_transaction.py#L472-L477)).
- Adapter `_encode` khóa currency theo `ResourceBinding.currency`, sai → `CurrencyMismatch`; nó chỉ chấp nhận `int/str/bytes/None/MinorMoney`, chặn `bool` và mọi kiểu khác ([adapter.py:220–234](../../../src/codology/adapter.py#L220-L234)). Bằng chứng Local: write currency `USD` trên binding khác → `CurrencyMismatch`, state không đổi ([test_transaction.py:479–483](../../../tests/test_transaction.py#L479-L483)).
- `ScopedUoW.register_mutation` dùng lại giá trị đọc được làm guard condition, nhưng chỉ với `str/int/MinorMoney` không phải `bool` ([engine.py:238–244](../../../src/codology/engine.py#L238-L244)).

Không có bước nào validate giá trị theo annotation `Money`/`Decimal` của declaration, không có khái niệm required/nullable/default cho value, và không có epoch/scale chung cho unit khác money. Đây là ranh giới giao C02/T9 ([property model §3](property-metadata-model.md#3-bảng-trạng-thái-c02-supported--descriptive--enforced--deferred)).

### 2.4 Equality, so sánh và units hiện có

- `MinorMoney` equality là structural: cùng `currency` và cùng `minor` mới bằng nhau; `-` đảo dấu minor, không đổi currency ([money.py:11–27](../../../src/codology/money.py#L11-L27)). `Decimal`, `float` hay `int` không tự so sánh ngang với `MinorMoney`.
- Predicate `Comparison` chỉ kiểm `op` và `_is_scalar`; adapter dịch sang SQL rồi bind `_encode` ([query.py:92–108](../../../src/codology/query.py#L92-L108), [adapter.py:237–257](../../../src/codology/adapter.py#L237-L257)). Vì thế so sánh đúng minor/currency có bằng chứng Local ([test_query.py:421–444](../../../tests/test_query.py#L421-L444)), nhưng **không** có kiểm tra field đang so sánh có kiểu `MinorMoney` hay không. So sánh text `"40000"` với số `40000` phụ thuộc kiểu lưu trữ/so sánh SQL, không phải hợp đồng value.
- Unit của money nằm trong giá trị (`currency`) và được pin thêm ở binding. Không có API quy đổi, không có FX và không có `comparisonUnit` runtime; `comparisonUnit`/`normalized_amount` trong [developer contract](developer-contract.md) là ý định thiết kế, chưa có enforcement. Thời lượng/duration trong [review S6-T3](../../../artifacts/sprint-6/reviews/S6-T3-C1.md#L35-L44) là ca nghiệp vụ cụ thể, không chứng minh codec duration tổng quát.
- Cursor canonical hóa `MinorMoney` thành `{"money": [currency, minor]}` để scope, không phải wire value ([query.py:362–398](../../../src/codology/query.py#L362-L398)).

### 2.5 Ba codec nội bộ — không có decode typed ở cửa đọc và không có wire

| Cơ chế | Mã hóa / giải mã | Dùng cho | Không phải |
| --- | --- | --- | --- |
| Adapter physical | `_encode`: `MinorMoney → int`, kiểu khác đi nguyên; SELECT trả raw record vào `QueryRow.values` | Guarded write, condition, predicate, page | Có bước decode về `MinorMoney`; có type tag; schema public |
| Ledger/outbox | `canonicalize`/`serialize` với tag riêng cho money, definition, ref; `_restore` dựng lại khi canonicalize intent | Intent fingerprint, dedup id, replay nội bộ ([ledger.py:107–187](../../../src/codology/ledger.py#L107-L187), [outbox.py:199–229](../../../src/codology/outbox.py#L199-L229)) | Codec public, có `wire_version`, integrity hay cam kết consumer cũ |
| Cursor | JSON + base64url, scope SHA-256, `{"money": [...]}` cho predicate | Phân trang có ràng buộc authorized query ([query.py:308–316](../../../src/codology/query.py#L308-L316), [query.py:380–412](../../../src/codology/query.py#L380-L412)) | Giá trị nghiệp vụ có thể đọc/tự dựng ở consumer |

Kết luận **Static/Local**: hiện có *nửa* vòng round-trip theo nghĩa encode khi ghi và so sánh đúng khi lọc, nhưng không có decode về kiểu có unit ở cửa đọc; không có generic codec public và không có public wire value. Không dùng codec ref của T12 hay codec ledger làm bằng chứng cho phần này.

## 3. Hợp đồng `Value` tối thiểu đề xuất (P0, chưa duyệt)

<a id="proposed-semantics"></a>

### 3.1 Value không vòng đời là gì

`Value` là hình dạng cấu trúc được khai báo và đóng băng; một *runtime value* là dữ liệu bất biến có kiểu cụ thể đi qua query/write/effect. Đề xuất giữ nguyên ranh giới sau:

| Mặt | Declaration `Value` | Runtime value |
| --- | --- | --- |
| Vai trò | Tên kiểu cho property, `result`, `payload`; metadata tĩnh | Giá trị thực được mã hóa, so sánh và chép vào snapshot |
| Identity | Tùy chọn; khi có thì tường minh, không suy từ class | Không có canonical key, không có instance revision |
| Vòng đời | Không create/resolve/update/delete, không state mode | Bất biến; chỉ được tạo lại từ dữ liệu đã decode hoặc snapshot |
| Quyền | Không mang grant; export không cấp quyền | Không tự cấp quyền đọc/ghi; vẫn đi qua cửa query/invoke |
| Lưu trữ | Không có bảng riêng | Gắn vào cột đã map hoặc vào payload snapshot có tag nội bộ |
| Ví dụ | `class Money(Value): amount: Decimal; currency: str` | `MinorMoney("USD", 40000)` trên binding `currency="USD"` |

"Không lifecycle" không có nghĩa là "không có giá trị": value vẫn được validate khi tạo, được so sánh và được chép bền dưới dạng snapshot tại commit ([object model §4](object-model.md#4-instance-bốn-hình-dạng-và-ranh-giới) giữ `ResolvedObject` là handle có vòng đời, đối lập với value). Không cấp cho `Value` key, revision, grant hay resolver mới.

### 3.2 Tập runtime tối thiểu

| Kiểu | Đề xuất P0 | Lý do / nguồn | Không được suy ra |
| --- | --- | --- | --- |
| `str`, `int`, `None` | Giữ trong predicate/write; `None` chỉ khi contract/binding cho phép | Đã có Local ở `_is_scalar`/`_encode` | Mọi cột text là scalar hợp lệ theo annotation |
| `MinorMoney(currency, minor)` | Kiểu money duy nhất của P0: int minor + currency pinned | Exactness/validation đã có Local ([money.py](../../../src/codology/money.py)) | Có FX, đổi đơn vị hay so sánh với `Decimal`/`float` |
| `Value` payload | Chỉ dạng typed snapshot theo đúng tập field đã khai | `payload_of`/`_snapshot` đã có Local ([outbox.py](../../../src/codology/outbox.py#L187-L219)) | Payload là object sống hay chứa handle có quyền |
| `bool` | Loại khỏi value number và predicate | Đã chặn ở ba cửa | `bool` là `int` |
| `Decimal`, `float` | Không đi qua adapter/predicate; `Decimal` chỉ là input cho `from_decimal` | `[money.py:28–47]`; tránh lossy | `Decimal` là kiểu lưu trữ runtime |
| `bytes` | Không cam kết đọc/predicate; đề xuất thu hẹp về một trong hai: chấp nhận hoặc từ chối đồng nhất | Hiện write nhận nhưng predicate từ chối (§2.2) | Hành vi write hiện tại là hợp đồng đọc |
| Unit khác money, date/time, percentage | Để descriptive/deferred có trigger (T13-D7) | [meta-model §21](../05-ontology-meta-model.md#sec-21) nêu research, chưa có runtime | Annotation tên unit là enforcement |

Mọi mở rộng phải đi qua `T13-D1`; không tự thêm kiểu vì một fixture mới rồi gọi đó là đã hỗ trợ.

### 3.3 Validation theo lớp

| Lớp | Kiểm đề xuất | Bằng chứng hiện trạng | Ca âm tính |
| --- | --- | --- | --- |
| Declaration/Link | Class đóng băng, annotation tĩnh; `result`/`payload` đúng kind `Value`; value không identity không được đặt tên ở module khác | Static/Local §2.1 | Sai kind, sửa class sau freeze, field lạ |
| Construction | Kiểu và unit hợp lệ trước khi value tồn tại: `currency` text, `minor` int không bool, `Decimal` finite và scale đúng | Local §2.3 | `float`, bool, `Decimal("12.345")` với exponent 2 |
| Adapter gate | Mọi giá trị vào SQL đi qua codec đã định; currency khớp binding; cột phải nằm trong mapping | Local `_encode`/`InvalidColumn`/`CurrencyMismatch` | Sai currency, kiểu lạ, cột không map |
| Engine/author | Guard dùng giá trị đã decode cùng kiểu; handler không tự ép kiểu text thô thành money | Local một phần ([engine.py:238–244](../../../src/codology/engine.py#L238-L244)); typed decode là đề xuất | Cột text `"40000"` đọc thô rồi tự `int()` trong handler |
| Effect payload | Tập field khớp declaration; mỗi field canonicalize được; dedup ổn định | Local ([outbox.py:187–229](../../../src/codology/outbox.py#L187-L229)) | Field thiếu/thừa, live object, tag lạ |

Validation ở declaration không thay validation ở runtime: `amount: Money` chỉ là tên annotation cho đến khi có ánh xạ kiểu được owner chốt (`T13-D2`, nối `T9-D1/D2`).

### 3.4 Equality, units và exactness

| ID | Quy tắc đề xuất | Trạng thái |
| --- | --- | --- |
| C08-R1 | `Value` declaration không có instance/canonical key/revision/grant; runtime value bất biến | Static cho declaration; Đề xuất cho runtime shape |
| C08-R2 | Tập P0 chỉ gồm §3.2; mọi kiểu khác là deferred có trigger, không phải non-goal | Đề xuất; Local cho phần đã có |
| C08-R3 | Equality money là cùng `currency` **và** cùng `minor`; không so số trần với money, không `bool`–`int` | Local cho `MinorMoney`; Đề xuất cho cửa predicate/write |
| C08-R4 | So sánh money chỉ pushdown khi field được map và predicate currency khớp binding; ngược lại từ chối trước page/count, state không đổi | Local cho exact predicate và `CurrencyMismatch`; Đề xuất cho field-type check |
| C08-R5 | Unit là một phần của giá trị; `currency` lấy từ value và phải khớp pin của binding | Local |
| C08-R6 | Không quy đổi currency/unit ngầm trong equality, predicate, mutation hay payload | Đề xuất giữ; FX/conversion là `T13-D5` |
| C08-R7 | Exactness: `minor` là int; mọi từ `Decimal` phải scale đúng, `float` bị từ chối, không làm tròn | Local ([money.py](../../../src/codology/money.py), [test_transaction.py:472–477](../../../tests/test_transaction.py#L472-L477)) |
| C08-R8 | Codec phải reject field/type/tag không nhận diện được; không fallback sang raw value hay client-side postfilter | Đề xuất cho adapter decode; Local cho canonicalize/cursor reject |
| C08-R9 | Payload snapshot chép value đã canonicalize tại commit; không chứa handle sống hay secret | Local một phần ([outbox.py](../../../src/codology/outbox.py)); redaction do T3-D6 |
| C08-R10 | Lỗi value (sai unit/precision/type/codec) trả mã framework có thể xử lý; không trả page một phần, count lệch hay message xác nhận tồn tại | Đề xuất; nối `T9-D7`, `T3-D6`, `T12-D3` |

### 3.5 Phạm vi codec

- **P0 đề xuất:** giữ codec adapter nội tiến trình, bổ sung bước decode có kiểu ở cửa đọc (physical int + `binding.currency` → `MinorMoney`) để đóng vòng round-trip của §4.2. Đây là thay đổi runtime trong S9, không phải việc đã làm ở S7.
- **Canonicalize/ledger/cursor:** giữ là codec nội bộ cho intent, dedup và scope; không công bố thành API value và không dùng làm bằng chứng wire ([ledger.py](../../../src/codology/ledger.py), [query.py](../../../src/codology/query.py)). Tag nội bộ không được coi là schema công khai.
- **Public wire value:** chỉ khi owner chọn (`T13-D4`), với schema version riêng, trường type/unit rõ và chính sách integrity do owner chốt. Không tự suy từ `T12-D1/D2` (wire ref) hay từ bảng SQLite. Không trộn payload value vào wire ref.
- **Generic codec registry/conversion:** không nằm trong P0; quyết định riêng ở §5, không được ngụ ý đã hỗ trợ vì có vài kiểu codec nội bộ.

## 4. Fixture C08 — round-trip qua adapter, so sánh đúng, reject sai

<a id="fixtures"></a>

Mọi ca dùng lại declaration/handler của ví dụ Procurement/Finance và wiring SQLite, rồi lặp trên backend đối chứng theo [adapter contrast §5](adapter-contrast.md#5-fixture-chung--nguyên-declaration-và-handler-khác-mapping-vật-lý). Không serialize value giữa hai deployment; mỗi deployment encode/decode bằng codec của chính nó. Đọc state bền bằng connection độc lập của fixture. Cột **Local** là bằng chứng đã có; **Đề xuất S9** là kết quả phải thu.

### 4.1 Thiết lập chung

```python
class PurchaseOrder(ObjectType):
    identity = "procurement.purchase_order"
    version = "1.0.0"
    keyType = "PO"

    status: str
    approved_amount: MinorMoney        # runtime type; ánh xạ từ Money(Value) là T13-D2
```

`ResourceBinding` pin `currency="USD"`, cột `approved_amount` lưu integer minor. Seed có `PO-4` với `MinorMoney("USD", 40000)` và `status="APPROVED"`. Principal có grant đọc definition/tenant/scope hợp lệ. Giữ nguyên fixture của [test_query.py:421–444](../../../tests/test_query.py#L421-L444) và [test_transaction.py:472–483](../../../tests/test_transaction.py#L472-L483) làm nền Local; không viết lại handler hay predicate.

### 4.2 F-C08-ROUNDTRIP — encode/decode qua adapter

| Bước | Kết quả quan sát được | Bằng chứng hiện trạng | Hợp đồng S9 |
| --- | --- | --- | --- |
| Guarded write `approved_amount = MinorMoney("USD", 40000)` | `_encode` → int `40000` bind vào `UPDATE`; version tăng đúng một | **Local**: [adapter.py:220–234](../../../src/codology/adapter.py#L220-L234), [adapter.py:289–341](../../../src/codology/adapter.py#L289-L341) | Lặp trên backend đối chứng; cùng giá trị logic, schema khác |
| Connection độc lập đọc cột | int `40000`, không có cột currency riêng | **Local**: mapping pin currency ([adapter.py:176–219](../../../src/codology/adapter.py#L176-L219)) | Không đổi pin currency thành cột dữ liệu do caller tự khai |
| Query đọc lại | **Hiện trả raw int** trong `QueryRow.values` | **Local**: [adapter.py:769–777](../../../src/codology/adapter.py#L769-L777) | **Đề xuất**: decode thành `MinorMoney("USD", 40000)`, bằng giá trị đã ghi; field khác vẫn theo policy C02 |
| Handler đọc value đã decode | Dùng `minor`/`currency` có kiểu, không tự `int()` text thô | **Chưa chứng minh** | Giá trị đúng kiểu; write tiếp vẫn guarded cùng revision |
| Lặp trên PostgreSQL đề xuất | Cùng expected value, không đổi declaration/handler | **Chưa chứng minh** | Không so câu SQL hay thời gian; chỉ so value/outcome ([adapter contrast §7](adapter-contrast.md#7-tiêu-chí-kiểm-cùng-transaction-vật-lý)) |

### 4.3 F-C08-COMPARE — so sánh hợp lệ

| Ca | Kết quả mong đợi S9 | Bằng chứng hiện trạng |
| --- | --- | --- |
| `Comparison("approved_amount", "==", MinorMoney("USD", 40000))` | Page gồm `PO-4`, count đúng, không row tenant/scope khác | **Local**: [test_query.py:421–444](../../../tests/test_query.py#L421-L444) |
| Guard condition dùng cùng value | Guard khớp → apply; khác → `StalePlan`, không ghi đè | **Local**: [engine.py:238–244](../../../src/codology/engine.py#L238-L244), [adapter.py:314–341](../../../src/codology/adapter.py#L314-L341) |
| `MinorMoney("USD", 40000) == MinorMoney("USD", 40000)`; khác minor hoặc khác currency → không bằng | Equality structural, không phụ thuộc Python object identity | **Local**: [money.py:11–23](../../../src/codology/money.py#L11-L23) |
| So sánh value của field có annotation không phải money (nếu owner chọn field-type check) | Từ chối trước pushdown; không page/count | **Đề xuất**, nối `T9-D1/D2` và `T13-D2` |

### 4.4 F-C08-UNIT — sai đơn vị

| Ca | Kết quả mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- |
| Write `MinorMoney("EUR", 40000)` trên binding `USD` | `CurrencyMismatch`; không row/ledger/outbox mới; state giữ nguyên | **Local**: [test_transaction.py:479–483](../../../tests/test_transaction.py#L479-L483) |
| Predicate `MinorMoney("EUR", 40000)` trên binding `USD` | Từ chối trước `COUNT(*)`/page; không fallback sang so minor trần | **Local** cho `_encode` ở `_pushdown_predicate`; Đề xuất cho envelope cuối |
| So sánh `MinorMoney("USD", 40000)` với `MinorMoney("EUR", 40000)` | Không bằng; không tự quy đổi | **Local** cho structural eq; Đề xuất cho mọi cửa |
| Yêu cầu đổi `USD → VND`/đơn vị khác | Không hỗ trợ trong P0; ghi deferred có trigger, không trả kết quả giả | **Đề xuất** `T13-D5/T13-D7` |

Không lấy thông điệp `CurrencyMismatch` hiện tại làm cam kết redaction: nó nêu currency cụ thể (§2.3), là đầu vào của quyết định error envelope (`T9-D7`, `T3-D6`).

### 4.5 F-C08-PRECISION — sai độ chính xác

| Ca | Kết quả mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- |
| `MinorMoney.from_decimal(Decimal("12.34"), "USD", exponent=2)` | `minor == 1234` | **Local**: [test_transaction.py:473](../../../tests/test_transaction.py#L472-L477) |
| `MinorMoney.from_decimal(Decimal("12.345"), "USD", exponent=2)` | `ValueError`; không làm tròn, không row | **Local**: cùng test ở trên |
| `MinorMoney.from_decimal(0.1, "USD")` | `TypeError` trước khi vào adapter | **Local**: [money.py:31–33](../../../src/codology/money.py#L31-L33) |
| `MinorMoney("USD", 1.5)` / `Decimal("1.5")` vào `_encode` | `TypeError`; state không đổi; không tự `int()` | **Local**: [money.py:18–23](../../../src/codology/money.py#L18-L23), [adapter.py:229–234](../../../src/codology/adapter.py#L229-L234) |
| Cột lưu text `"40000"` rồi decode theo contract money | Lỗi framework có mã, không page/handler một phần | **Chưa chứng minh**: hiện raw text vào `values` (§2.2); là hợp đồng decode S9 |

### 4.6 F-C08-TYPE — sai kiểu

| Ca | Kết quả mong đợi | Bằng chứng hiện trạng |
| --- | --- | --- |
| `MinorMoney("USD", True)` | `TypeError` vì `bool` không phải minor int | **Local**: [money.py:21–22](../../../src/codology/money.py#L21-L22) |
| `Comparison("amount", "==", True)` / `["A"]` | `UnsupportedSecureQuery`; state không đổi, không lọc client | **Local**: [query.py:344–359](../../../src/codology/query.py#L344-L359) |
| Write `Decimal`, `float`, object lạ | `TypeError` tại `_encode` trước SQL | **Local**: [adapter.py:229–234](../../../src/codology/adapter.py#L229-L234) |
| `bytes` ở predicate | `UnsupportedSecureQuery` dù write chấp nhận — phải chọn thống nhất ở `T13-D1` | **Local**: [query.py:344–347](../../../src/codology/query.py#L344-L347) vs [adapter.py:229–234](../../../src/codology/adapter.py#L229-L234) |
| Effect payload sai tập field / field không canonicalize được | `InvalidEffectPayload`; không outbox row, không ghi nghiệp vụ | **Local**: [outbox.py:187–219](../../../src/codology/outbox.py#L187-L219), [test_outbox.py:382–396](../../../tests/test_outbox.py#L382-L396) |
| Annotation `amount: UnknownValue` không resolve | Không tự tạo runtime type; từ chối hoặc deferred theo `T13-D2`, không coi là đã validate | **Chưa chứng minh**: annotation là text thô (§2.1) |

### 4.7 Không được dùng làm ca thành công

Không ghi PASS cho encode/decode nếu chỉ quan sát được int trong cột; không mask value thô bằng `None`, không trả page rỗng kèm count thật, không ép kiểu ở client để "khớp" expected, không đổi fixture thành mock provider, và không thay ca reject bằng refusal của capability khác. SQLite từ chối traversal `navigable` là hồi quy an toàn của C06, không thay thế ca value ([property model §4.3](property-metadata-model.md#43-từ-chối-toàn-capability)).

## 5. Quyết định owner — tách generic codec, conversion và FX

<a id="owner-decisions"></a>

Mọi dòng là đề xuất; không dòng nào tự thành đã duyệt và không dòng nào dùng để đánh fail task khác.

| ID | Quyết định | Đề xuất / trigger | Hệ quả nếu chọn | Không được suy ra |
| --- | --- | --- | --- | --- |
| T13-D1 | Tập runtime type tối thiểu công bố | Giữ §3.2 (str/int/None + `MinorMoney` + typed payload); mở rộng khi có field thật cần | Cần codec, fixture và support matrix cho kiểu mới | Annotation tên kiểu là kiểu runtime đã hỗ trợ |
| T13-D2 | Ánh xạ declaration `Money(Value)` → runtime `MinorMoney` và nguồn unit | Chưa chọn; hiện là quy ước tên + `binding.currency` | Cần grammar/metadata hoặc registry; sửa fixture field-type | `Money(Value)` tự tạo instance có validation |
| T13-D3 | Nơi validate value và mã lỗi tương ứng | Theo lớp §3.3; chốt mã value-level riêng hay dùng lại `UnsupportedSecureQuery`/`InvalidEffectPayload` | Đổi envelope, test reject, old consumer | `CurrencyMismatch` hiện tại đã redaction đầy đủ |
| T13-D4 | Phạm vi codec: adapter nội bộ hay public wire value | P0 nội bộ; public wire chỉ khi có consumer ngoài tiến trình | Wire cần schema version, type/unit tag, integrity và compat test — **riêng** với `T12-D1/D2` (wire ref) | Codec ledger/cursor là wire API; value đi trong ref wire |
| T13-D5 | Generic conversion/FX | **Deferred**; trigger: ca nghiệp vụ thật cần đổi currency/unit. Khi chọn phải khai source/target/quote version và audit theo [developer contract](developer-contract.md) | Cần policy tỷ giá, nguồn tin cậy, version và fixture replay | `ATOMIC`/outbox hay `comparisonUnit` kéo theo FX |
| T13-D6 | Equality/unit semantics công bố | Strict same-type + same-unit, không coercion | Consumer phải so bằng kiểu đã khai; fixture cross-unit reject | `40000 USD == 40000 EUR` hay `Decimal == MinorMoney` |
| T13-D7 | Unit khác money (duration, percentage, date) | Descriptive/deferred đến khi có use case và unit rõ | Cần codec/validation riêng, không dùng chung money codec | Ví dụ duration S6 là codec duration tổng quát |
| T13-D8 | Version/tiến hóa của `Value` có identity | Nối `T4-D6`/`T19`: khi public hóa, đổi field/unit/type là breaking hay additive do owner chốt | Semantic diff và compat fixture cho consumer cũ | `Value` không identity hôm nay nên không bao giờ cần version |

Các quyết định T1-D*, T2, T3-D6, T4-D5/D6, T8-D*, T9-D1/D2/D7, T10-D*, T11-D*, T12-D1/D2, T18 và T19 vẫn do task tương ứng sở hữu; C08 không thay thế chúng.

## 6. Tự đối chiếu S7-T13

| Tiêu chí S7-T13 | Nơi đáp ứng | Trạng thái |
| --- | --- | --- |
| Chốt Value tối thiểu không lifecycle | §3.1–§3.2, C08-R1/R2 | Đề xuất P0; bằng chứng Static/Local cho nền |
| Validation/equality/units/exactness và codec cần hỗ trợ | §2.3–§2.5, §3.3–§3.5, C08-R3–R10 | Đề xuất; Local trích source/test, phần decode là hợp đồng S9 |
| Tách declaration `Value` khỏi runtime kiểu cụ thể | §1.1 nguyên tắc 1–2, §2.1–§2.2, bảng §3.1 | Tuân thủ; không dùng `Money(Value)` làm instance |
| Ca encode/decode round-trip qua adapter | §4.1–§4.2 (có bước Local lẫn gap decode) | Đặc tả S9; nửa encode có Local, decode chưa chứng minh |
| So sánh hợp lệ; reject sai unit/precision/type | §4.3, §4.4, §4.5, §4.6 | Đặc tả có mã/expected state; phần lớn có Local làm nền |
| Quyết định riêng generic codec/conversion hay FX | §3.5, `T13-D4/D5/D7` | Tách bạch; FX/codec public là deferred có trigger |
| Tách runtime hiện tại / semantics đề xuất / owner choice | §1.1, §2, §3, §5, non-claims | Tuân thủ; không ghi đề xuất thành kết quả đã chạy |
| Không hạ scope sản phẩm | §1.2, §3.2, `T13-D1/D5/D7`, non-claims | Giữ C08 là nền tảng; deferred có trigger, không xóa C-ID |

## 7. Non-claims và liên kết

**Non-claims**

- Không có codec public, wire value, generic conversion, FX hay typed decode nào được cài đặt/chạy trong Sprint 7; fixture §4 chưa được thực thi.
- `MinorMoney` và `CurrencyMismatch` là bằng chứng của một đại lượng cụ thể, không phải property contract hay generic value codec; `canonicalize`/cursor là tiến trình nội bộ.
- Không đánh PASS cho C08/F01/F03/F10/runtime/production/release; không đổi status plan, profile hay tài liệu đã bàn giao khác.
- `T13-D1–D8` là đề xuất chờ owner; không có ngưỡng số hay lựa chọn công nghệ chưa duyệt được dùng để đánh fail.

**Liên kết**

- [Sprint 7](../../sprint-plans/sprint-7.md) · [Roadmap](../../PLAN.md) · [Ma trận sản phẩm F/C](../../product-readiness.md#ma-tran-core-ontology)
- [Profile sản phẩm](product-scope-profile.md) · [Đối chứng adapter](adapter-contrast.md) · [Property/type/metadata](property-metadata-model.md) · [Object model](object-model.md) · [ObjectRef](object-ref.md) · [Định danh definition](definition-identity.md) · [Định danh instance](instance-identity.md) · [Chính sách chất lượng](quality-compatibility-policy.md) · [Mô hình tin cậy](trust-model.md)
- [Meta-model §21](../05-ontology-meta-model.md#sec-21) · [Developer contract](developer-contract.md) · [Consumer contract](consumer-contract.md) · [Evolution](evolution-and-cross-domain.md#2-hợp-đồng-tiến-hóa-và-versioning)
- Source: [primitives](../../../src/codology/declarations/primitives.py) · [money](../../../src/codology/money.py) · [adapter](../../../src/codology/adapter.py) · [query](../../../src/codology/query.py) · [ledger](../../../src/codology/ledger.py) · [outbox](../../../src/codology/outbox.py) · [linking](../../../src/codology/linking.py)
- Test/review: [declarations](../../../tests/test_declarations.py) · [query](../../../tests/test_query.py) · [transaction](../../../tests/test_transaction.py) · [outbox](../../../tests/test_outbox.py) · [Review S6-T3](../../../artifacts/sprint-6/reviews/S6-T3-C1.md)
- Worker record: [S7-T13](../../../artifacts/sprint-7/s7-t13-worker.md)
