# Host cài policy plugin (registry, lifecycle và security provider)

[← Tài liệu developer](README.md) · [Adapter SDK cho tác giả adapter ngoài](adapter-sdk.md) · [Host authority và vận hành](host-operations.md) · [Package adapter tham chiếu](../../adapter_packages/replenishment_reference_adapter/README.md)

Trang này là tuyến của **host** khi cài một plugin đã được tin cậy: cài
package riêng → host pin selection tường minh → đăng ký từ metadata →
activate tường minh → (nếu plugin là security provider) nối vào cửa
authority hiện hành. Bốn trạng thái tách bạch và trạng thái trước không
kéo trạng thái sau:

- *installed*: distribution có trong môi trường. Trình quản lý package
  quyết định điều đó; vào môi trường không có nghĩa được chạy.
- *registered*: host giữ `PluginDescriptor` trong registry của mình.
  Đăng ký không bao giờ gọi factory.
- *allowed*: một `PluginSelection` trong allowlist của host pin đúng
  plugin ID, đúng version và — trên đường installed — đúng distribution.
- *active*: host đã gọi `activate` tường minh và factory trả về handle.
  Chỉ lúc đó route mới lộ.

Plugin là **code tin cậy chạy in-process, không phải sandbox**: registry
chỉ quyết định ứng viên nào đã cài được phép chạy, không kiểm chứng việc
chạy có an toàn không. Host chỉ cài/chọn package mà mình tin cậy; cài
đặt hay chọn plugin không cấp thêm quyền nghiệp vụ nào.

## 1. Cài đặt

Cài như adapter tham chiếu trong [Adapter SDK](adapter-sdk.md): build
wheel của `codology` và package plugin, cài non-editable vào một môi
trường riêng cạnh nhau. Ví dụ với package tham chiếu
(`codology-replenishment-reference-adapter`):

```bash
uv build --wheel --out-dir dist-core .
uv build --wheel --out-dir dist-adapter adapter_packages/replenishment_reference_adapter
uv venv .venv-plugins
uv pip install --python .venv-plugins/Scripts/python.exe --no-deps dist-core/*.whl dist-adapter/*.whl
```

Trên POSIX, đường interpreter tương đương là `.venv-plugins/bin/python`.
Từ package index hoặc wheel của tác giả, lệnh tương đương là cài
`codology` và package plugin của bạn vào cùng một môi trường. Package
tham chiếu khai phụ thuộc `codology>=0.1.0,<0.2.0` và công bố descriptor
của nó trong entry-point group `codology.plugins.v1`, dưới tên
`replenishment.reference-read` phiên bản `0.1.0`, plugin API `1`. Chỉ
nhập bề mặt registry của `codology` không nạp module của package đã cài:

```python
import sys

import codology.plugins  # noqa: F401

assert "replenishment_reference_adapter" not in sys.modules
```

## 2. Host pin selection và đăng ký từ metadata

Host khai báo các plugin API version mình hỗ trợ và allowlist gồm các
selection pin đúng ID/version (và distribution trên đường installed).
Không có ngôn ngữ version specifier và không có "tương thích tạm được":
version phải khớp đúng từng ký tự.

```python
import sys

from codology.plugins import PluginRegistry, PluginSelection

registry = PluginRegistry(
    supported_api_versions={"1"},
    selections=[
        PluginSelection(
            "replenishment.reference-read",
            "0.1.0",
            distribution="codology-replenishment-reference-adapter",
        )
    ],
)
assert "replenishment_reference_adapter" not in sys.modules  # installed != imported
registered = registry.register_installed()
assert registered == ("replenishment.reference-read",)
assert not registry.is_active("replenishment.reference-read")  # registered != active
assert registry.active("replenishment.reference-read") is None
print(registered)
```

Đường installed chỉ đọc metadata package: ứng viên được khớp theo tên
entry point, tên distribution đã chuẩn hoá và version distribution
**trước khi** ứng viên nào được load, nên candidate chưa được chọn không
bao giờ bị import. Mọi candidate khớp được resolve và load trước khi
descriptor nào được đăng ký, và ID/version trong descriptor cùng plugin
API version được kiểm trước khi factory chạy. Refusal ở bất kỳ khâu nào
cũng không để lại gì đã đăng ký hay active từ lời gọi đó — không
environment lookup, không selection mặc định, không fallback:

- `PluginNotInstalled` — không distribution đã cài nào cung cấp plugin
  đã pin.
- `PluginNotAllowed` — distribution đã cài nhưng tên distribution hoặc
  version không khớp selection (kể cả descriptor đã đăng ký trực tiếp
  nhưng version lệch selection khi activate).
- `DuplicatePluginId` — ID đã đăng ký, hoặc nhiều hơn một candidate đã
  cài cùng khớp một selection. Host phải pin đúng một distribution.
- `PluginLoadRefused` — candidate đã chọn load thất bại.
- `IncompatiblePlugin` / `InvalidPluginDescriptor` — descriptor load về
  lệch ID/version so với selection, plugin API không được hỗ trợ, hoặc
  descriptor hỏng shape.

Bên cạnh đường metadata, host cũng đăng ký trực tiếp một descriptor đã
import bằng đường riêng tin cậy qua `registry.register(descriptor)`
(selection không pin `distribution` ở đường này). Allowlist vẫn bắt
buộc: activate một plugin không có selection khớp bị `PluginNotAllowed`,
activate plugin chưa đăng ký bị `PluginNotRegistered`, và đăng ký không
bao giờ gọi factory.

## 3. Activate tường minh

Factory chỉ chạy khi host gọi `activate` và nhận activation config do
host sở hữu. Với plugin tham chiếu, config cần `binding_request` (một
`AdapterBindingRequest` host tự dựng như mục 3 của
[Adapter SDK](adapter-sdk.md)) và `source_path` (đường nguồn host sở
hữu); `lifecycle_recorder` là callable tuỳ chọn nhận dấu vòng đời
không nhạy cảm. Config là mapping in-process của host: không đưa
credential vào declaration hay snapshot, và hook không nhận config
(mục 4).

```python
handle = registry.activate(
    "replenishment.reference-read",
    {
        "binding_request": binding_request,  # host tự dựng, xem adapter-sdk.md
        "source_path": source_path,          # host sở hữu
        "lifecycle_recorder": marks.append,  # tuỳ chọn
    },
)
```

Thiếu hay sai config là refusal tại chỗ, registration được giữ nguyên
để host thử lại với config đúng — đoạn dưới chạy nguyên vẹn trên môi
trường mục 1 và cho đúng kết quả này:

```python
from codology.plugins import PluginActivationRefused

try:
    registry.activate("replenishment.reference-read")
except PluginActivationRefused as exc:
    print("refused:", exc)
# refused: plugin 'replenishment.reference-read' refused to activate with this config.
assert registry.registered_ids == ("replenishment.reference-read",)
assert not registry.is_active("replenishment.reference-read")
```

Activate plugin đã active bị `PluginAlreadyActive` từ chối trước khi
factory chạy; factory raise hay trả handle rỗng cũng là
`PluginActivationRefused` và không lộ route nào. Route của một plugin
chỉ tồn tại khi plugin đó active trong chính registry của host.

## 4. Lifecycle hook: thứ tự, quyền hạn và cleanup

Descriptor có thể khai hai hook tuỳ chọn `on_activate` /
`on_deactivate`. Hook chỉ chạy qua `activate` / `deactivate` /
`deactivate_all` của registry — không bao giờ tự chạy, và không nằm
trong handler hay transaction. Request nghiệp vụ lặp/replay không lặp
lifecycle: activate plugin đã active và deactivate plugin chưa active
đều bị từ chối trước khi chạm factory/hook.

- **Activate:** factory dựng handle từ config của host, rồi
  `on_activate` chạy với handle đó **trước khi** plugin được công bố là
  active. Đoạn chạy được dưới đây dùng một descriptor host tự khai để
  thấy đúng thứ tự này (factory chạy một lần khi activate, không chạy
  lúc đăng ký):

  ```python
  from codology.plugins import (
      PluginDescriptor,
      PluginRegistry,
      PluginSelection,
  )

  marks = []


  def factory(config):
      return object()  # handle host nhận lại nguyên vẹn từ activate()


  def on_activate(handle, context):
      marks.append(
          f"activate {context.plugin_id}@{context.version} "
          f"(api {context.api_version}, phase {context.phase})"
      )


  def on_deactivate(handle, context):
      marks.append(f"deactivate phase={context.phase}")


  registry = PluginRegistry(
      supported_api_versions={"1"},
      selections=[PluginSelection("example.local", "1.0.0")],
  )
  registry.register(
      PluginDescriptor(
          "example.local", "1.0.0", "1", factory,
          on_activate=on_activate, on_deactivate=on_deactivate,
      )
  )
  assert marks == []  # đăng ký không chạy factory hay hook

  handle = registry.activate("example.local", {"host_owned": "value"})
  assert handle is not None and registry.is_active("example.local")
  registry.deactivate("example.local")
  assert not registry.is_active("example.local")

  print("\n".join(marks))
  # activate example.local@1.0.0 (api 1, phase activate)
  # deactivate phase=deactivate
  ```

- **Hai cửa sổ lỗi khi activate, hai chủ sở hữu cleanup.** Factory
  raise trước khi trả handle: factory tự dọn phần xây dở của nó, không
  hook nào chạy vì chưa có handle. `on_activate` raise sau khi factory
  đã cấp handle: registry gọi `on_deactivate` đúng một lần để dọn
  handle đó (lỗi cleanup không che mất refusal activate), không công bố
  plugin là active, và giữ registration để host thử lại.
- **Deactivate:** registry rút handle khỏi tập active **trước** khi
  `on_deactivate` chạy, nên lỗi teardown vẫn để plugin inactive và hook
  không bao giờ chạy hai lần cho một lần activate. `deactivate_all`
  dừng plugin theo thứ tự ngược với lúc activate, vẫn thử mọi plugin
  dù một hook lỗi, rồi mới từ chối bằng `PluginDeactivationRefused` nêu
  tên các plugin lỗi.
- **Teardown không sửa kết quả đã commit.** Kết quả nghiệp vụ host đã
  nhận — kể cả một commit đã xong — đứng nguyên vẹn dù teardown sau đó
  lỗi; lỗi teardown được báo như refusal riêng
  (`PluginDeactivationRefused`, hay `PluginNotActive` khi deactivate
  lại), không gập vào outcome nghiệp vụ.
- **Quyền hạn của hook rất hẹp.** Hook nhận handle và một
  `PluginLifecycleContext` bất biến gồm đúng bốn trường: `plugin_id`,
  `version`, `api_version` và `phase` (`"activate"` hay
  `"deactivate"`). Hook không nhận activation config, grant, unit of
  work hay khả năng ghi nghiệp vụ nào.

Plugin tham chiếu dùng đúng hợp đồng này: khi host truyền
`lifecycle_recorder` trong activation config (mục 3), hook ghi một dấu
không nhạy cảm mỗi phase — dạng
`activated replenishment.reference-read@0.1.0 (api 1)` — và deactivate
luôn đóng bound adapter. Dấu không chứa `source_path` hay binding
request; không truyền recorder thì hook vẫn đóng adapter, chỉ không
ghi dấu.

## 5. Chọn security provider qua cửa authority của host

Một plugin đã active có thể làm **security provider**: host chọn nó
khi dựng `HostPolicyAuthority` hiện hành, và provider chỉ tham gia qua
cửa đó — không có đường authorize song song.

```python
from codology.host.authority.policy import HostPolicyAuthority

authority = HostPolicyAuthority(
    sessions,  # SessionRegistry host sở hữu, xem host-operations.md
    provider_registry=registry,
    provider_id="<plugin-id-cua-provider>",
)
```

- Cả hai tham số provider bắt buộc cùng có hoặc cùng vắng; registry
  phải là `PluginRegistry` thật và ID là text hợp lệ, sai shape bị
  từ chối ngay lúc dựng. Không chọn provider thì hành vi như cũ.
- Authority **không tự activate** provider. Đăng ký/allowlist/activate
  vẫn là hành động trên registry (mục 2–3); authority chỉ tra handle.
  Provider chưa activate hoặc đã deactivate thì mọi kiểm tra bị từ chối
  ngay, không fallback và không dùng verdict của lần gọi trước.
- Mỗi `authorize()` và mỗi `snapshot()` đều tra `registry.active(...)`
  tại thời điểm kiểm tra và hỏi provider đúng một lần bằng một
  `SecurityProviderRequest` host dựng: subject, tenant, revision
  (membership incarnation), operation, definition, claims và scopes —
  chép từ bản đọc session live và target host đã chọn. Request không
  chứa `Principal`, `ReadGrant`, grant hay session value. Với
  `snapshot()`, request không có operation/definition/claims/scopes:
  đó là veto ở mức subject/tenant trên toàn bộ grant set live, và các
  kiểm tra từng tuple quyền của cửa đọc vẫn áp nguyên vẹn lên snapshot
  host trả.
- Provider trả lời bằng protocol `decide(request) -> bool`, đọc nguồn
  chính sách của chính nó **live mỗi lần gọi** và không cache verdict
  để dùng cho operation sau. Chỉ đúng `True` (kiểu `bool` chính xác)
  mới qua cửa này.
- Thứ tự kiểm tra không đổi và không bị bypass: (1) target hợp lệ,
  (2) đọc live session/grant, (3) mọi claim bắt buộc ở mọi scope phải
  có trong grant live và claim chính phải duy nhất, (4) provider
  verdict, (5) host mới mint `Principal`/`ReadGrant` hẹp cho đúng lần
  gọi đó. Provider allow không cứu được grant đã thu hồi tại nguồn,
  scope thiếu hay claim mơ hồ; provider deny/lỗi chặn cả khi host đủ
  quyền. Provider không mint được `Principal`/`ReadGrant`, không tự
  trả authority thay verdict, và không waive claim bắt buộc nào.
- Mọi đường đi qua cùng cửa này đều chịu provider gate: `authorize()`,
  `snapshot()`, đường invoke qua `PrincipalBoundary.decide` và callback
  phê duyệt của approval authority.
- Lưu ý không nhầm vai: `replenishment.reference-read` là **read
  adapter**, không phải security provider. Provider phải là plugin của
  package tin cậy do host chọn; cách nối này được kiểm trên lab bằng
  descriptor do host đăng ký trong
  `tests/test_security_provider.py` và
  `tests/test_replenishment_host_order.py`.

## 6. Đọc refusal của provider và của profile host

Refusal của cửa authority là một văn bản đồng nhất — `host policy did
not authorize this operation` — không chứa chi tiết backend hay của
provider. Thuộc tính `reason` của `PolicyRefused` là để host audit nội
bộ, và ở bước provider nó phân biệt:

- `denied` — provider trả lời `False` cho request này.
- `authority` — provider thiếu handle active (chưa activate/đã
  deactivate), provider raise, handle không có `decide` callable, hoặc
  provider trả bất kỳ giá trị nào khác đúng `True`. Host không dùng lại
  verdict cũ: cùng ticket chạy lại được sau khi nguồn provider hồi
  phục, và refusal không hủy session.

Trên profile replenishment qua host
(`examples/replenishment/host_order.py`, hàm
`place_composed_order_via_host`), các kiểm tra vẫn là các kiểm tra
riêng trước handler, theo thứ tự: invoke claim của root, invoke claim
của child trong cùng một target (thiếu một trong hai đều deny), query
claims cho Product/Warehouse/Supplier và PurchaseOrder, một write
claim riêng cho từng field của purchase-order create, rồi engine nhận
principal hợp nhất và callback `write_authorizer` ủy quyền lại từng
field live lúc staging. Module này không đăng ký/kích hoạt plugin và
không tự dựng principal/grant nào; host sở hữu authority store, session
registry, ticket và plugin registry.

- Thiếu quyền gốc/con/write, grant bị thu hồi tại nguồn, hay provider
  deny/lỗi → `HostOrderRefused` với đúng văn bản đồng nhất ở trên,
  trước khi handler chạy: không order row, ledger entry hay outbox
  intent (observer độc lập thấy zero delta).
- Thiếu quyền đọc kết quả (`record` trên root) là một kiểm tra riêng
  sau commit: outcome vẫn `COMMITTED` nhưng `result_visible=False`,
  không order identity/product/quantity. Kết quả bị che đúng contract
  đọc kết quả hiện hành — không tuyên bố rollback một commit đã xong.

## 7. Giới hạn

- Chỉ package do host tin cậy mới được cài và chọn. Registry quyết
  định plugin nào *được chạy*, không biến package lạ thành an toàn —
  in-process plugin không phải ranh giới cách ly.
- Không discovery mặc định, không fallback, không version-range: mọi
  selection là exact pin do host khai, và đường installed không import
  candidate chưa được chọn.
- Không credential trong declaration. Activation config chỉ là mapping
  in-process host sở hữu truyền cho factory; hook chỉ nhận context bốn
  trường (mục 4) và provider chỉ nhận request host dựng (mục 5).
- Provider phải tự đọc nguồn live mỗi lần `decide`; host không cache
  verdict. Grant live từ session registry vẫn là nguồn quyền bắt
  buộc — provider chỉ chặn thêm, không cấp thay.
- Bằng chứng của tuyến này nằm ở `tests/test_plugin_registry.py`,
  `tests/test_plugin_lifecycle.py`, `tests/test_security_provider.py`
  và `tests/test_replenishment_host_order.py` trên fixture lab, cùng
  kiểm cài sạch non-editable ở mục 1–4. Third-party không tin cậy, IAM
  thật hay provider cần nới quyền nằm ngoài trang này.

## 8. Lỗi registry thường gặp

| Lỗi | Khi nào | Host đọc / làm gì |
|---|---|---|
| `PluginNotInstalled` | Selection pin distribution không có trong môi trường | Cài đúng distribution đã pin, rồi gọi lại `register_installed()` |
| `PluginNotAllowed` | Đã cài nhưng distribution/version lệch selection, hoặc plugin không có trong allowlist | Sửa selection cho khớp đúng bản đã kiểm duyệt; không có nâng cấp ngầm |
| `DuplicatePluginId` | ID đã đăng ký hoặc nhiều distribution cùng khớp một selection | Gỡ bản trùng; pin đúng một distribution |
| `PluginLoadRefused` | Candidate đã chọn load thất bại | Kiểm tra lại package đã cài; không candidate khác bị đụng tới |
| `IncompatiblePlugin`, `InvalidPluginDescriptor` | Descriptor lệch ID/version, plugin API không hỗ trợ, hoặc hỏng shape | Chọn lại đúng plugin/version/API host hỗ trợ |
| `PluginNotRegistered` | `activate` một ID registry chưa giữ | Đăng ký trước (mục 2); activate không tự đăng ký |
| `PluginActivationRefused` | Thiếu/sai activation config, factory lỗi, hoặc `on_activate` lỗi (đã cleanup một lần) | Registration còn nguyên; sửa config rồi activate lại |
| `PluginAlreadyActive` | Activate plugin đã active | Bỏ qua: factory không chạy lại vì lời gọi lặp |
| `PluginNotActive` | `deactivate` plugin chưa active | Bỏ qua: hook không chạy lại vì lời gọi lặp |
| `PluginDeactivationRefused` | `on_deactivate` lỗi, hoặc `deactivate_all` có plugin lỗi | Plugin đã rút khỏi active; outcome đã commit đứng nguyên; đọc tên plugin lỗi trong refusal |
| `PolicyRefused` (`denied` / `authority`) | Provider trả `False`, hoặc thiếu handle/lỗi/giá trị không đúng `True` | Đọc mục 6: kiểm tra lại nguồn provider và grant live; cùng ticket chạy lại được, session không bị hủy |
