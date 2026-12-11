# Host authority và vận hành

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Authority host-local, login/bootstrap/grant/fixture/recovery, phiên, policy, launcher/RPC và entry point operator từ README trước.

## Kho authority host-local

`codology.host.authority.store.AuthorityStore` lưu authority trên một file SQLite riêng, không dùng chung với DB nghiệp vụ. Schema được version ở cả bảng `schema_meta` và `PRAGMA user_version`; mỗi lần đọc hoặc ghi đều kiểm schema, khóa ngoại và liên kết trước khi truy vấn. Account có ID không tái dùng, login unique, trạng thái và epoch/hash; tenant, membership theo `(subject, tenant)` với incarnation, role grant và permission grant theo operation/definition/action/scope đều bền qua restart. Revoke membership tăng incarnation nên grant của incarnation cũ hết hiệu lực; grant trùng hoặc trỏ tới chủ thể không tồn tại bị từ chối trong cùng transaction với audit quản trị.

```python
from codology.host.authority.store import AuthorityStore

store = AuthorityStore("authority.sqlite3")
store.initialize()  # chỉ một lần, trên file mới
store.create_account("subject-1", "alice@example.test", actor="operator")
store.create_tenant("tenant-a", "Tenant A", actor="operator")
store.add_membership("subject-1", "tenant-a", actor="operator")
authority = store.authority_for("subject-1", "tenant-a")  # None nếu không còn live
```

Kho chỉ lưu dữ liệu authority: không xác thực credential, không chọn policy và không cấp phiên. Mọi mutation cần `actor` quản trị và ghi audit cùng transaction. Mở lại file sau restart giữ nguyên identity/membership; file có schema lạ, version khác, bảng/cột lệch hoặc grant dangling bị từ chối thay vì tự sửa. Đường deployment dùng bootstrap operator ở phần dưới; store chỉ `initialize()` rồi tạo account bằng API thô không có dấu bootstrap nên `provision` operator từ chối. Kho không tự cấp session hay ánh xạ sang `Principal`; `codology.host.authority.session` giữ phiên và đọc kho ở mỗi cửa kiểm.

## Đăng nhập host-local

`codology.host.authority.login.HostLogin` kiểm credential do host quản lý ở điểm vào console do launcher sở hữu, không đi qua OMP. Verifier dùng `argon2-cffi` với profile chuẩn `RFC_9106_LOW_MEMORY` của Argon2id (`m=65536`, `t=3`, `p=4`, salt 16 byte do thư viện sinh, hash 32 byte); dependency pin trong extra `host`. Chỉ hash `argon2id`, version 19 và tham số trong giới hạn cấu hình (`t` 2–10, `m` 19456–262144 KiB, `p` 1–8, hash 32–64 byte, salt 16–64 byte) mới được đưa cho thư viện verify; hash lạ, lệch version, tham số ngoài biên hoặc chuỗi hỏng bị từ chối, không thử thuật toán khác.

```python
from codology.host.authority.store import AuthorityStore
from codology.host.authority.login import HostLogin, hash_credential

store = AuthorityStore("authority.sqlite3")  # đã bootstrap qua host.console
login = HostLogin(store, "login-guard.sqlite3")  # guard là file riêng, cố định
identity = login.login("alice@example.test", passphrase)
# identity.account_id là ID nội bộ; không có tenant, permission hay session
stored_hash = hash_credential(passphrase)  # provisioning lưu hash này
```

`login()` kiểm rate limit bền, tra account theo login NFC, verify đúng một lần với chi phí tương đương cho account không tồn tại/hash thiếu/corrupt, rồi từ chối chung `login was not accepted` cho sai mật khẩu, không tồn tại, disabled, hash hỏng hoặc lỗi kho. Đăng nhập thành công trả `LoginIdentity(account_id, credential_epoch)` sau khi đọc lại account để xác nhận còn active và epoch chưa đổi; hash cũ trong biên được rehash theo profile hiện hành bằng update có điều kiện theo epoch, nên reset cạnh tranh không bị ghi đè và login bị từ chối nếu epoch đã đổi. Lỗi chỉ mang mã lý do thô (`credentials`, `throttled`, `unavailable`) cho audit nội bộ của host; message không chứa login, mật khẩu hay hash.

Bộ đếm thử nằm trong file SQLite riêng (`login-guard.sqlite3`), không lẫn với kho authority: 5 lần sai/5 phút khóa account 5 phút, 100 lần sai/15 phút khóa toàn host 5 phút; bộ đếm bền qua restart launcher. Login tối đa 256 ký tự, mật khẩu 1–1024 ký tự, cả hai chuẩn hóa NFC và không cắt chuỗi; input sai bị từ chối trước khi hash. Mật khẩu, hash và salt không được ghi vào guard, audit hay thông điệp lỗi.

Giới hạn: `login()` trả `LoginIdentity` chứ không cấp tenant, permission hay phiên; phiên nằm ở `codology.host.authority.session` phía dưới. Blocklist mật khẩu phổ biến đầy đủ, MFA/SSO, ACL hệ điều hành do code tạo và stress đa tiến trình vẫn thuộc host task sau. Launcher nên truyền `RestoreAnchor` làm `restore_guard` cho cả `HostLogin` và `SessionRegistry`; nếu không, chỉ đường `verify-restore` của operator khóa lại credential. `uv run pyright` toàn repo vẫn có nợ cũ; dùng lệnh Pyright giới hạn ở trên.

## Bootstrap và provisioning operator

`codology.host.authority.bootstrap.HostBootstrapper` là đường quản trị tạo admin đầu tiên trên kho trống và provision thêm danh tính/membership; `codology.host.console` cung cấp console terminal và lệnh `python -m codology.host.console`. Cả hai chạy ngoài OMP: trong gói hiện tại không có tool, callback hay request nghiệp vụ nào được nối tới đây, và không có biến môi trường hay flag bỏ qua console. Passphrase chỉ được nhập hai lần không echo tại terminal; `BootstrapRequest`/`ProvisionAccountRequest` không có trường mật khẩu và CLI không có `--password`.

Điều kiện operator (deployment phải bảo đảm, không phải thứ code tự suy ra):

- Owner/đơn vị vận hành chỉ định người operator và kênh console; phần này chưa thay T3-D7 hay chứng nhận bảo mật.
- Store và thư mục cha do tài khoản OS của operator kiểm soát bằng ACL; cùng UID/SID bị compromise nằm ngoài bảo đảm, giống threat model host.
- Terminal tương tác thật; stdin/stdout bị chuyển hướng thì `trusted=False` và lệnh từ chối trước khi hỏi secret.
- `--operator` là nhãn audit do người vận hành tự khai, không lấy từ OS, OMP, session hay metadata runtime và không được xác thực bằng mật khẩu.

Bootstrap đầu tiên mở schema, account admin đầu tiên, tenant, membership và audit trong **một** transaction. Kho đã có bất kỳ bảng nào, schema lạ, file không phải SQLite hoặc DB nghiệp vụ đều bị từ chối và không được sửa; `initialize()` thô của `AuthorityStore` không tạo dấu bootstrap nên provisioning sau đó từ chối. Không có default password, self-signup hay retry tự động trên kho hỏng. Provision chỉ tạo identity + membership; không cấp role, permission nghiệp vụ hay session, nên admin đầu tiên không có quyền nghiệp vụ ngầm.

```bash
python -m codology.host.console bootstrap \
  --store authority.sqlite3 --account-id subject-1 --login alice@example.test \
  --tenant-id tenant-a --tenant-name "Tenant A" --operator operator-a

python -m codology.host.console provision \
  --store authority.sqlite3 --account-id subject-2 --login approver@example.test \
  --tenant-id tenant-a --operator operator-a
```

```python
from codology.host.authority.bootstrap import BootstrapRequest, HostBootstrapper
from codology.host.console import TerminalConsole

# Test/deployment tin cậy có thể cấp OperatorConsole khác; trusted=True là
# cam kết của deployment, không phải thứ code tự chứng minh.
bootstrapper = HostBootstrapper("authority.sqlite3", TerminalConsole())
receipt = bootstrapper.bootstrap(
    BootstrapRequest(
        account_id="subject-1",
        login_name="alice@example.test",
        tenant_id="tenant-a",
        tenant_display_name="Tenant A",
        operator_label="operator-a",
    )
)
```

Passphrase policy: NFC, 12–1024 ký tự, không ký tự điều khiển, từ chối giá trị phổ biến trong blocklist khởi đầu và giá trị trùng account/login/tenant; hash Argon2id theo profile của `codology.host.authority.login`, không lưu plaintext. Audit ghi actor nhãn operator, action `host.bootstrap` / `identity.provision`, chỉ ID và membership, không mật khẩu/hash. Provision không tạo role hay permission nên cấp quyền nghiệp vụ vẫn là thao tác quản trị riêng có audit.

Giới hạn: bootstrap/provision không cấp session hay policy; phiên nằm ở `codology.host.authority.session`, còn policy/permission live do `codology.host.authority.policy` đọc tại cửa nghiệp vụ. MFA/SSO và ACL do code tạo nằm ngoài phạm vi. Một tiến trình chạy cùng tài khoản OS có thể gọi đúng CLI này nếu nó tự mở được terminal; H06 phải cô lập child và phần này không claim chống same-UID. Blocklist phổ biến mới là tập khởi đầu, chưa phải danh sách đầy đủ.

## Cấp và thu hồi grant qua console operator

`codology.host.authority.grants.HostGrantAdmin` là đường operator cấp/thu hồi role và permission trên kho authority đã bootstrap; `codology.host.console` thêm bốn lệnh `grant-role`, `revoke-role`, `grant-permission`, `revoke-permission`. Chạy ngoài OMP/RPC, không có tool hay request nghiệp vụ nào nối vào. Mỗi lệnh cần terminal tương tác, câu xác nhận `GRANT`/`REVOKE` và định danh rõ account, tenant, scope cùng role hoặc bộ operation/definition/action; stdin/stdout bị chuyển hướng thì từ chối trước khi hỏi. Không có grant ngầm theo login hay tên account, và không cấp cho membership không active.

```bash
python -m codology.host.console grant-role \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --role approver --scope team1 --operator operator-a

python -m codology.host.console revoke-role \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --role approver --scope team1 --operator operator-a

python -m codology.host.console grant-permission \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --operation query --definition purchase_order --action read \
  --scope team1 --operator operator-a

python -m codology.host.console revoke-permission \
  --store authority.sqlite3 --account-id subject-1 --tenant-id tenant-a \
  --operation query --definition purchase_order --action read \
  --scope team1 --operator operator-a
```

Mỗi thay đổi đi qua `AuthorityStore`: mutation và audit `role.grant` / `role.revoke` / `permission.grant` / `permission.revoke` commit trong một transaction, actor là nhãn `--operator` tự khai, đích là `account/tenant` kèm chi tiết role/scope hoặc operation/definition/action/scope. Receipt CLI chỉ in action, account, tenant, scope và target; receipt API là các metadata đó. Không đọc hay in passphrase, hash hay secret. Grant trùng, grant không tồn tại, sai tenant, membership bị thu hồi, confirm sai hoặc input kết thúc đều bị từ chối mà không thêm audit thành công; kho lạ hoặc thiếu không bị bootstrap lại.

Giới hạn: terminal tương tác chỉ là điều kiện do host kiểm tra, không thay ACL hệ điều hành hay chống cùng UID/SID. Lệnh này chỉ sửa nguồn authority; `codology.host.authority.policy` đọc trạng thái mới ở operation tiếp theo, còn cho phép/từ chối tại cửa nghiệp vụ vẫn thuộc T13. Không tạo session hay credential và không thay audit của bootstrap/recovery.

## Chuẩn bị fixture nghiệp vụ tổng hợp

`codology.host.fixture` là đường operator tạo và seed một file SQLite nghiệp vụ
tổng hợp cho profile tích hợp host, chạy ngoài OMP/RPC qua lệnh
`python -m codology.host.console prepare-fixture`. Dữ liệu và DDL lấy nguyên từ
`conformance.fixtures` (mặc định) hoặc `conformance.field_fixture` (khi dùng
FIELD mapping); declaration, handler và adapter không đổi, không ghi vào kho
authority và không cần credential hay DSN.

```bash
python -m codology.host.console prepare-fixture \
  --target .tmp/fixtures/h08-business.sqlite3 \
  --binding declared
```

`--target` bắt buộc, là đường dẫn tương đối tới một file `.sqlite3` **mới** nằm
dưới `.tmp/fixtures/` trong workspace. Đường dẫn tuyệt đối, `..`, đuôi khác,
đích đã tồn tại (kể cả kho authority) hoặc nằm ngoài vùng fixture đều bị từ
chối; retry hay seed lỗi không ghi đè hay xóa dữ liệu có sẵn. Sau khi seed,
lệnh mở một kết nối đọc riêng (`mode=ro`) để kiểm đúng một dòng cho mỗi
(loại, key, tenant), scope/revision đúng seed và sổ yêu cầu rỗng trước khi in
receipt.

Receipt là một dòng JSON chỉ gồm metadata không bí mật: `profile`, `kind`,
`target` tương đối, `business_keys`, `tenants`, `scopes`, `row_counts`,
`system_columns` và hai dấu vân tay `schema_fingerprint`/`seed_fingerprint`
(digest của DDL và dòng seed, không phải hash credential). Không có passphrase,
giá trị hash, secret hay DSN trong receipt, output hay lỗi.

```bash
uv run pytest -q tests/test_host_fixture.py
```

Giới hạn: đây là fixture SQLite tổng hợp cho một profile tích hợp; không phải
bằng chứng PostgreSQL/T14, không xác thực danh tính hay kiểm cửa nghiệp vụ,
không mở retention/migration và không thay ACL hay kênh secret do owner quyết.


## Reset, disable và khôi phục credential

`codology.host.authority.recovery.HostRecovery` là đường operator thay hoặc thu hồi credential, mở lại tài khoản bị khóa bằng credential mới và xử lý hậu quả của một lần restore kho authority. Nó chạy trên console tin cậy của `host_console`, ngoài OMP; không có tool, callback hay request nghiệp vụ nào được nối vào. Mỗi thao tác cần nhãn operator tự khai và câu xác nhận đúng. Thao tác cài credential mới hỏi passphrase hai lần không echo, không bao giờ hỏi hay hiển thị mật khẩu/hash cũ.

- `reset` thay credential của account đang active và tăng `credential_epoch` trong cùng transaction với audit; account disabled bị từ chối để không mở lại ngầm.
- `disable` đặt status disabled, xóa hash và tăng epoch trong cùng transaction. Nếu đó là admin host cuối cùng còn active, phải gõ `LOCKOUT` thay vì `DISABLE`; receipt ghi `last_admin_lockout=true`.
- `recover` chỉ dùng cho account disabled: cài credential mới và active lại trong cùng transaction sau câu `RECOVER`. Đổi status bằng API thô không làm credential cũ đăng nhập lại vì hash đã bị xóa.
- `init-recovery` tạo file anchor một lần; `check-restore` so kho với anchor; `verify-restore` (câu `RESTORE`) khóa lại mọi account cũ hơn anchor và bỏ floor của account đã mất.

```bash
python -m codology.host.console init-recovery \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a

python -m codology.host.console reset \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host.console disable \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host.console recover \
  --store authority.sqlite3 --anchor recovery.sqlite3 \
  --account-id subject-1 --operator operator-a

python -m codology.host.console check-restore \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a

python -m codology.host.console verify-restore \
  --store authority.sqlite3 --anchor recovery.sqlite3 --operator operator-a
```

Anchor là một file SQLite riêng, **nằm ngoài bản backup của kho authority**. Nó chỉ ghi account ID, epoch, trạng thái kỳ vọng và nhãn operator; không chứa passphrase hay hash. Mỗi credential change được plan trong anchor, áp bởi kho authority trong một transaction kèm audit, rồi confirm lại; crash giữa hai bước để lại event `planned` và khóa đường đăng nhập cho tới khi operator `verify-restore`. Sau restore, account có epoch thấp hơn floor hoặc active trở lại dù floor ghi disabled bị khóa lại với epoch ít nhất bằng floor và hash bị xóa.

Diễn tập restore đã chạy trên SQLite file-backed: bootstrap + `init-recovery`; copy `authority.sqlite3`; `reset`/`disable` admin; dừng launcher rồi copy bản cũ trở lại; `check-restore` báo `epoch_below_floor`; login qua `restore_guard` bị từ chối trước khi verify credential; `verify-restore` khóa lại account; cả passphrase cũ và passphrase mới đều fail; `recover` với passphrase khác mở lại đúng account đó, còn passphrase cũ vẫn fail. Đây là diễn tập file-level trên SQLite, không phải PITR của database server.

Giới hạn thực tế:

- Anchor và store do tài khoản OS của operator kiểm soát bằng ACL; code không kiểm OS user/SID, không tạo ACL, không mã hóa và không claim OS isolation. Cùng UID/SID đọc hoặc sửa file, hoặc gọi thẳng API/CLI, nằm ngoài bảo đảm.
- `--operator` là nhãn tự khai; recovery không xác thực danh tính người ngồi console.
- Mất anchor thì mất khả năng phát hiện rollback; chỉ `init-recovery` lại trên kho có lịch sử thu hồi đã biết. Không re-arm tự động.
- Profile hiện tại có đúng một host administrator: account của dòng audit `host.bootstrap`. Không có role đa admin mới, không có policy DSL hay thay đổi authorization runtime.
- Anchor chỉ bảo vệ credential. Phiên `codology.host.authority.session` kiểm incarnation membership hiện hành nên revoke/regrant không hồi sinh phiên cũ; `codology.host.authority.policy` đọc role/grant live ở mỗi operation, còn enforcement cửa nghiệp vụ thuộc T13. Bộ đếm đoán sai của `codology.host.authority.login` không bị reset ở đây và tự hết theo cửa sổ H02.

## Phiên local phía host

`codology.host.authority.session.SessionRegistry` giữ phiên trong bộ nhớ của tiến trình parent và chỉ mở từ `LoginIdentity` do `HostLogin` trả. `open()` nhận tenant như selector rõ ràng, phải là membership đang active của subject đã xác thực và không có giá trị mặc định; phiên bind subject, epoch credential, incarnation membership, tenant và child/channel. Không nhận credential, grant hay principal từ agent, không lưu role/permission hay hash trong phiên. Ticket là object rỗng trong process, không có ID, bearer/refresh token hay dạng serialize; registry hay process khác không dùng lại được ticket đó.

```python
from codology.host.authority.session import SessionRegistry

sessions = SessionRegistry(authority, restore_guard=anchor)  # anchor H04, không bắt buộc
ticket = sessions.open(identity, tenant="tenant-a", child="child-1", channel="pipe-1")
grants = sessions.authorize(ticket, child="child-1", channel="pipe-1")  # grant đọc lại mỗi lần
sessions.record_activity(ticket, child="child-1", channel="pipe-1")  # chỉ activity người dùng
sessions.logout(ticket)  # hoặc sessions.close() lúc exit
```

Mỗi `authorize()` kiểm child/channel, hạn idle 15 phút và hạn tuyệt đối 8 giờ từ lúc login bằng đồng hồ monotonic (`time.monotonic`), rồi đọc lại account/membership trong một lần đọc nhất quán. Epoch credential đổi, membership thu hồi hoặc cấp lại với incarnation mới, account/tenant không active, kho lỗi/sai schema hoặc restore guard báo stale đều bị từ chối. Chỉ `record_activity()` gia hạn idle; tool/model chạy nền chỉ gọi `authorize()` nên không kéo dài phiên. Bất kỳ từ chối nào cũng hủy phiên ngay; logout, `close()` hay restart process cũng hủy, không replay hay khôi phục phiên cũ. `SessionGrantSet` trả role/permission đọc tại thời điểm kiểm để host dựng principal ở cửa nghiệp vụ; phiên không cache grant và không xuất ID hay secret ra protocol.

Giới hạn thực tế: đây là trạng thái trong một process, không phải OS sandbox; process khác cùng UID/SID không chia sẻ registry nhưng một process đã bị compromise có thể gọi API hoặc đọc memory, nên không có claim phân cách OS/người dùng. Launcher và kênh RPC đã có ở các phần dưới, nhưng phiên này vẫn không tự cấp quyền nghiệp vụ; policy/freshness nằm ở `codology.host.authority.policy`, cửa engine thuộc T13. Nếu không truyền `restore_guard`, phiên không tự phát hiện authority file cũ: operator vẫn phải stop launcher, `verify-restore` rồi mở lại.

## Nguồn policy hiện hành theo operation

`codology.host.authority.policy.HostPolicyAuthority` là lớp host đổi grant vừa đọc được sang authority của engine. Mỗi `authorize()` đi qua `SessionRegistry`: binding child/channel, hạn và restore guard H04 được kiểm, rồi membership/role/permission/scope được đọc lại từ kho authority trước khi dựng `Principal`, `ReadGrant` hoặc authority của callback. Không có grant hay principal được cache giữa hai operation; thay đổi đã commit tại nguồn thấy ở lần đọc tiếp theo.

```python
from codology.host.authority.policy import HostPolicyAuthority, OperationTarget, PermissionClaim
from codology.model.snapshot import DefinitionKey

policy = HostPolicyAuthority(sessions)
definition = DefinitionKey("purchase_order", "1.0.0")
target = OperationTarget(
    operation="query",
    definition=definition,
    claims=(PermissionClaim("purchase_order", "read", "purchase_order.read"),),
    scopes=("team1",),
)
decision = policy.authorize(ticket, child="child-1", channel="pipe-1", target=target)
```

`PermissionClaim` nối một quyền khai báo trong engine với các trường grant thật của host (operation/definition/action/scope); mọi scope yêu cầu cần grant hiện hành cho **mọi** claim. Operation nằm trong allowlist cố định `query`, `invoke`, `write`, `record`, `approval`; `write` dùng definition là resource identity và action là tên field logic, tách biệt quyền invoke/read. Giá trị mơ hồ, trùng, có wildcard hoặc ngoài allowlist bị từ chối. `decision.principal` và `decision.read_grant` chỉ chứa các quyền đã yêu cầu và đã được cấp, không chứa hash, credential hay role thô. `approval_provider()` trả authority đọc lại ngay tại callback cho `ApprovalAuthorityProvider` hiện có, kể cả khi replay; principal sai subject/tenant hoặc nguồn lỗi đều trả revoked.

Operator thu hồi bằng API quản trị thật trên cùng kho (`revoke_permission`, `revoke_role`, `revoke_membership`, audit trong transaction): lượt gọi ngay sau commit không còn thấy grant cũ. Membership bị thu hồi hoặc cấp lại với incarnation mới cũng khóa ticket cũ; đăng nhập và grant mới phải được thiết lập lại. Mọi từ chối dùng một thông điệp chung, lý do chỉ dành cho audit được bảo vệ của host.

Giới hạn thực tế: anchor H04 chỉ bảo vệ credential; trạng thái membership/role/grant sau restore được đọc từ nguồn hiện hành, không được anchor xác minh. Lớp này chỉ cấp authority đầu vào cho cửa engine hiện có; nó không chạy query/invoke/reconcile/approval, không thay declaration hay binding, không tạo policy DSL hay quyền ngầm, không dựng ref/cursor và không thay đổi kết quả đã commit. Kiểm authorization và thu hồi đầy đủ tại cửa nghiệp vụ vẫn thuộc T13; không có fixture H08, OMP thật hay secret được dùng ở đây.


## Khởi chạy child OMP theo profile

`codology.host.launcher.launch_child()` khởi chạy đúng bản OMP đã pin (`omp/19.4.11`, kiểm bằng `--version` trước khi spawn) qua JSONL stdio, không qua shell. Mọi bản khác bị từ chối; không có đường fallback sang công cụ trực tiếp hay môi trường rộng hơn. Child JSONL được decode tường minh bằng UTF-8 với lỗi strict, không phụ thuộc locale mặc định của parent; trên Windows, mặc định cp1252 không còn làm hỏng launch probe khi frame `get_state` chứa ký tự ngoài ASCII.

```python
from pathlib import Path
from codology.host.launcher import LaunchProfile, launch_child

profile = LaunchProfile(workspace=Path("child-runtime"), child_id="child-1", channel_id="pipe-1")
with launch_child(profile) as child:
    observation = child.observation  # protocol, frame limits, tool names, secret channel
    startup_frames = child.drain_pending_frames()  # kênh RPC tiêu thụ frame startup trước khi đọc frame mới
```

Child chỉ nhận stdin/stdout là pipe, stderr đưa ra `DEVNULL`, một thư mục làm việc riêng đang trống và env allowlist tối thiểu của OS. Không truyền DSN, khóa API, mật khẩu hay biến secret vào child; không dùng shell, `--api-key`, `--auto-approve`, extension/hook, skill, rule, context file, LSP, PTY hay session bền. Cờ `--no-tools` với danh sách công cụ tích hợp trống vẫn cho phép đăng ký host tool qua `set_host_tools`: launcher đăng ký một tool probe vô hại, rồi đọc `ready` và `get_state` để xác nhận giới hạn frame, giao thức và đúng tập tool hiệu dụng, đồng thời kiểm không có `sessionFile`. Sai lệch sẽ đóng child và từ chối khởi chạy; H07 thay tool probe bằng tool của mình và sở hữu protocol sau đó.

`provider_credentials` mặc định là `none`, loại bỏ các biến HOME/profile khỏi env child. `omp_profile` là lựa chọn rõ ràng của operator khi cần model thật: child có thể đọc kho credential của chính OMP qua biến HOME, nhưng đây là kênh secret và không phải isolation. Profile khai quyền truy DB nghiệp vụ/kho secret hoặc yêu cầu isolation khác `trusted_local_same_uid` đều bị từ chối; launcher không tự tạo ACL, process identity riêng hay network boundary.

Giới hạn thật: OMP và `ctx` chạy cùng tài khoản OS với parent. Cùng UID/SID không phải phân cách: process đã bị compromise có thể đọc memory hoặc bất kỳ file nào tài khoản đó đọc được, kể cả DB/secret nếu chúng nằm trên máy. Env sạch và tool allowlist không đảo ngược quyền OS đó. Không có claim chống adversary cùng UID/SID, không thay thế T12/T13 và không khẳng định profile production đã được owner chấp nhận.


## Kênh RPC local gắn phiền

`codology.host.rpc.HostRpcChannel` nối child đã pin từ `launch_child` với phiên `codology.host.authority.session`: `open()` kiểm binding phiên trước khi gửi lệnh, thương lượng v2, đăng ký đúng danh sách tool do host khai qua `set_host_tools`, rồi đọc `get_state` để đối chiếu tool hiệu dụng. Chỉ tool phi nghiệp vụ với schema `additionalProperties: false`; đối số ngoài schema bị từ chối.

```python
from codology.host.rpc import HostRpcChannel, HostToolDefinition, ToolReply

channel = HostRpcChannel(child, sessions, ticket, [HostToolDefinition(...)])
observation = channel.open()  # subject/tenant lấy từ phiên, không từ agent
channel.prompt("Hãy gọi tool đã đăng ký đúng một lần")
served = channel.serve_one(lambda call, grants: ToolReply(("ok",)))
channel.close()
```

Mỗi callback `host_tool_call` được kiểm correlation (`id`/`toolCallId`) và schema chính xác (trường thừa hoặc khóa lặp bị từ chối), rồi `authorize()` lại ngay trước handler. Grant lấy từ phiên, không từ JSON agent. Mỗi lần chỉ phục vụ một call; `host_tool_cancel` trả đúng một kết quả lỗi và bỏ kết quả handler về sau; mất stdin/stdout không bao giờ trả thành công cho call đang chờ. Khung được giới hạn bởi `maxFrameBytes`/`maxReassembledFrameBytes` quan sát từ child, chunk phải liên tục và đúng `byteLength`; frame quá lớn, JSON khóa lặp, id lạ, replay hay quá hạn đều fail closed. Không nhận subject, tenant, permission, SQL hay principal từ agent và không có tool mở DB/admin/verifier.

Bằng chứng thật: `tests/test_host_rpc_live.py` (chỉ chạy khi đặt `CODOLOGY_HOST_RPC_LIVE=1`) dùng OMP thật, credential profile do operator cấp và một lượt model thật để nhận `host_tool_call` do chính OMP phát; correlation được in ra không chứa secret. Mặc định test này bị skip; `tests/test_host_rpc.py` kiểm cơ chế bằng frame giả lập và không phải bằng chứng callback thật.

Giới hạn: kênh này không phải cửa nghiệp vụ, không xác thực hay cấp quyền, không chứng minh T12 và không thay approval/revocation tại engine. Không có OS sandbox hay claim chống cùng UID/SID; provider/model và network chỉ hiện diện khi operator chọn `provider_credentials="omp_profile"`.

## Entry point phiên operator: login → tenant → child OMP

`codology.host.operator.OperatorSession` ghép các primitive host sẵn có thành một
entry point parent dùng lại được: `HostLogin`, `SessionRegistry`, launcher child
pinned và `HostRpcChannel`. `python -m codology.host.console session` bọc nó cho
operator trên terminal tin cậy. Một lượt mở phiên đọc passphrase không echo, xác
thực credential, yêu cầu tenant đã chọn là membership đang active, mở ticket
in-memory, spawn đúng một child OMP đã pin với `provider_credentials="none"`,
rồi mở kênh stdio với đúng một tool phi nghiệp vụ. Không có prompt, lượt model,
provider credential, DB nghiệp vụ hay quyền nghiệp vụ nào được chuyển vào child.

```bash
mkdir -p .tmp/host-session/child-1/workspace
python -m codology.host.console session \
  --store authority.sqlite3 --guard login-guard.sqlite3 \
  --login alice@example.test --tenant-id tenant-a \
  --workspace .tmp/host-session/child-1/workspace
```

Lệnh in một dòng metadata an toàn khi mở (`state=open`, subject/tenant nội bộ,
incarnation/epoch, child/channel ID do parent sinh, build/protocol, tool đã đăng
ký, `provider_credentials=none`) rồi nhận `check` hoặc `close`:

- `check` gọi lại H05 `authorize`, đọc live account/membership/epoch và không
  gia hạn idle. Session quá idle 15 phút, quá hạn tuyệt đối 8 giờ, credential bị
  reset/disable (epoch đổi) hoặc membership bị thu hồi/cấp lại đều bị từ chối;
  refusal đóng kênh/child, bỏ ticket và in `state=refused` (lý do chi tiết chỉ
  dành cho audit nội bộ, không in).
- `close`, EOF hay Ctrl-C đóng kênh/child trước, rồi bỏ ticket; `child_closed`
  trong dòng cuối xác nhận tiến trình con đã dừng. Ticket cũ không dùng lại
  được, và một `OperatorSession` chỉ mở một lần.

Khi một lượt mở phiên bị từ chối, thông điệp vẫn thống nhất
`refused: operator session was not accepted` để không lộ account/secret cho
caller không tin cậy. Operator cần biết chính xác dừng ở đâu có thể thêm
`--diagnostics PATH`; đây là lựa chọn tường minh, không bật mặc định. Mỗi lần
từ chối hoặc lỗi bất ngờ ghi thêm một dòng JSON vào file (append) với quyền
owner-only `0o600` khi nền tảng hỗ trợ, và in một dòng summary an toàn ra
stderr. Các trường chỉ gồm `stage`, `reason`, `detail`, `exception`,
`retry_after_seconds`, `occurred_at`: không có passphrase, hash, token, raw
exception/frame, account ID hay tenant selector. Trên Windows, file mode không
thay thế ACL; deployment owner vẫn bảo vệ đường dẫn bằng quyền OS.

Giữ nguyên lệnh đang dùng và chỉ thêm cờ chẩn đoán (ví dụ trong PowerShell):

```powershell
python -m codology.host.console session `
  --store authority.sqlite3 --guard login-guard.sqlite3 `
  --login alice@example.test --tenant-id tenant-a `
  --workspace .tmp/host-session/child-1/workspace `
  --diagnostics .tmp/host-session/diagnostics.jsonl
```

Các `stage` có thể gặp sau khi nhập passphrase là `login`, `membership`,
`session`, `launch`, `rpc`; lỗi trước đó là `terminal`, `secret` hoặc
`configuration`. `detail` giữ lý do đóng của primitive tương ứng (ví dụ
`credentials`, `throttled`, `workspace`, `version`, `executable`, `config`,
`expired`) và không nêu account nào. Có thể chia sẻ nguyên file diagnostic này
mà không kèm secret; nếu cần điều tra thêm, chạy `omp --version` và đối chiếu
với build đã pin `omp/19.4.11`.

```python
from pathlib import Path

from codology.host.authority.store import AuthorityStore
from codology.host.console import TerminalConsole
from codology.host.operator import OperatorDiagnosticLog, OperatorSession, OperatorSessionRequest

store = AuthorityStore("authority.sqlite3")
with OperatorDiagnosticLog(".tmp/host-session/diagnostics.jsonl") as diagnostics:
    with OperatorSession(
        store, TerminalConsole(), "login-guard.sqlite3", diagnostics=diagnostics
    ) as operator:
        receipt = operator.open(
            OperatorSessionRequest(
                login_name="alice@example.test",
                tenant_id="tenant-a",
                workspace=Path(".tmp/host-session/child-1/workspace"),
            )
        )
        operator.check()  # đọc lại authority; hết hạn/thu hồi sẽ đóng child và bỏ ticket
```

Passphrase chỉ đến từ `read_secret()` của console; không có trường request,
`--password`, biến môi trường, pipe hay file. Terminal không tương tác bị từ chối
trước khi hỏi secret. Child ID/channel ID mới được sinh cho mỗi lần mở và chỉ bind
vào ticket in-memory; ticket không đi vào child, wire RPC, log hay prompt. Chỉ
`host_operator_status` được đăng ký làm allowlist phi nghiệp vụ và không được
gọi, nên entry point không chạy lượt model và không có callback nghiệp vụ.

Giới hạn: đây là entry point lifecycle, không phải cửa nghiệp vụ hay T12/T13;
không cấp grant, không dùng fixture H08, không thay dispatcher/policy engine.
Terminal trust không thay ACL hệ điều hành và không chống process cùng UID/SID.
Test `tests/test_host_operator.py` chạy các ca valid/login sai/tenant ngoài
membership/idle/absolute expiry/thu hồi credential/mất child/lỗi startup/logout,
throttle, workspace không trống, executable thiếu, lỗi RPC và lỗi bất ngờ, cùng
redaction của diagnostic; handshake OMP thật chạy khi bản pin có trên máy và
không cần provider credential hay lượt model.

### Tool đọc nghiệp vụ qua launcher/RPC

`codology.host.business.HostReadToolset` là bề mặt đọc nghiệp vụ gắn một
`OperatorSession`. Caller cấu hình host truyền `toolset=` khi tạo session; session
đăng ký đúng hai tool `host_read_query` và `host_read_resolve` qua H07 thay cho
tool mặc định, rồi bind toolset vào ticket/child/channel sau khi kênh mở. Mỗi
`host_tool_call` do OMP phát được kiểm session, child/channel và policy live
(`HostPolicyAuthority`, operation `query`, `DefinitionKey` ghim và scope do host
chọn) trước khi gọi provider; tenant/subject/permission/handle không bao giờ lấy
từ đối số agent.

`host_read_query` nhận `definition` trong allowlist, `limit`, `count` và cursor
tùy chọn; nó chạy `query()`/`fetch`/`count` và trả projection đã chọn cùng handle
opaque. `QueryRow.as_ref()` và `VersionedRef` chỉ nằm trong parent; response không
có tenant/scope, row nội bộ hay lỗi backend. `host_read_resolve` nhận handle
opaque, tra lại ref đã lưu, kiểm lại grant/tenant/scope/revision live rồi mới
`resolve`, nên không dựng ref từ JSON. Handle và cursor là token CSPRNG có hạn
dùng, giới hạn số lượng, gắn ticket/child/channel/subject/tenant và bị xóa khi
`close`/hết phiên; handle giả, cũ, của phiên khác hoặc đã đóng đều trả đúng một
câu từ chối, không kèm row/count/cursor/lỗi.

`OperatorSession.prompt()`/`serve()` chỉ dành cho caller như vậy; console
`session` mặc định vẫn không gửi prompt. Một lượt model thật cần
`provider_credentials="omp_profile"`, tức child đọc profile OMP đã cài qua cơ chế
launcher hiện có; không có secret nào được host đọc, sao chép hay in. Bằng chứng
thật là `tests/test_host_business_live.py` (chỉ chạy khi đặt
`CODOLOGY_HOST_BUSINESS_LIVE=1`): login host, child OMP thật, `host_read_query`
và `host_read_resolve` do model phát, projection được đối chiếu bằng kết nối
SQLite độc lập, và handle bị từ chối sau khi đóng phiên. `tests/test_host_business.py`
kiểm tenant trùng key, page/cursor, thu hồi grant, revision stale, handle giả/cũ/
khác phiên, input thừa và đóng phiên bằng frame điều khiển.

Giới hạn: đây là cửa đọc `query`/resolve của hai lát cắt trên SQLite declared
binding; chưa phải invoke/record/approval, chưa chứng minh T13 hay support matrix,
và không phải OS sandbox. Cùng UID/SID vẫn ngoài guarantee.

### Biên principal: danh tính đã xác thực → engine

`codology.host.authority.principal.PrincipalBoundary` là cửa duy nhất biến phiên host đã
xác thực thành `Principal` lõi. Mỗi lần `decide()` đọc lại policy live cho
`OperationTarget` do host chọn, đối chiếu subject/tenant với grant set độc lập
từ kênh RPC, rồi mới trả authority; phiên hết hạn, bị thu hồi, mất binding,
thiếu grant hoặc nguồn policy không sẵn đều bị từ chối. Trường danh tính/quyền
do caller tự khai (`subject`, `tenant`, `permissions`, `grants`, `scope` và các
biến thể camel/snake/kebab) bị chặn ở `self_declared` trước khi ra quyết định.
Boundary không gọi provider hay handler; `HostReadToolset` đi qua boundary này
ngay trước mỗi `query`/`resolve`, nên refusal chỉ trả một câu `read refused`.

`tests/test_host_principal_boundary.py` dùng verifier/session/policy thật với
danh tính tổng hợp tạo mới, quan sát bằng provider đếm số lần gọi; lượt OMP thật
vẫn là `tests/test_host_business_live.py` ở trên, không dựng frame hay principal
giả làm bằng chứng chốt.

Giới hạn: đây là cửa principal cho lát cắt đọc `query`/resolve trên SQLite
declared binding; chưa phải T13 (thu hồi grant tại các cửa), invoke/record/
approval hay support matrix, và không phải OS sandbox.

### Cổng quyết định đọc có kiểu

`codology.host.read.authority.HostReadSnapshot` là snapshot chỉ sống trong một
yêu cầu, tạo từ cấu hình quyền của host và một lần đọc policy live. Nó không
nhận grant từ caller: host xác định subject, tenant, scope, `DefinitionKey`,
operation, field và directed Link; các lượt query tạo `QueryPolicy` với revision
gắn vào cursor. Policy bị đọc lại cho page tiếp theo, route từng hop và exact
resolve, nên thay đổi quyền làm cursor/ref tiếp tục bị từ chối thay vì dùng lại
quyền cũ. Query/refusal không phân biệt field hoặc target vắng mặt với đối
tượng bị ẩn.

Function invocation và các dependency-read có tuple quyền riêng; không suy
quyền query hay Link từ quyền invoke. Cùng ranh giới host-owned phù hợp để dùng
cho Action với permission riêng, nhưng điều đó không có nghĩa Action entry
point đã nối vào `HostReadSnapshot` hoặc được kiểm chứng ở đây. Freshness hiện
là lần đọc nguồn authority cho từng yêu cầu/gate; chưa có SLA thời gian hoặc
IAM ngoài host.

### Invoke qua claim gốc và claim con qua launcher/RPC

`codology.host.invoke.HostBusinessToolset` ghép bề mặt đọc với
`HostInvokeToolset` và đăng ký thêm đúng một tool `host_business_invoke` cạnh
`host_read_query`/`host_read_resolve` qua cùng kênh H07. Agent chỉ gửi input
nghiệp vụ (hai handle opaque, reason, số đơn vị tiền và request key); mọi định
danh, tenant, permission, grant, scope và phiên bản do host chọn. Trước mỗi
callback, host kiểm live claim gốc (`purchase_order.approve`), claim con
(`budget.reserve`) theo từng scope và cả hai `ReadGrant` riêng của read set.
Host cũng giữ field-write claim riêng theo resource identity, logical field và
scope; chỉ field thực tế handler đăng ký mới được kiểm qua authority hiện hành,
không suy quyền ghi từ read hay cột được map. Sau đó host lấy ref đã lưu từ
`HostReadToolset.ref_for()` (không dựng ref từ JSON) và gọi `engine.invoke` với
`DefinitionKey` ghim. Ref/rows vẫn nằm trong parent.
Engine chạy handler gốc và child đã khai báo; trước khi commit, business writes,
request ledger và outbox intents đều được enlist trong cùng transaction. Ngay
sau khi exact guarded plan được áp dụng, host đọc lại authority live cho invoke
của Action và dependency, từng dependency read và đúng logical fields của plan,
đối chiếu resource/key/revision/tenant/scope với refs concrete đã cấp. Caller
không truyền grant cho gate này. Revoke hoặc authority unavailable tại gate
cuối làm rollback toàn bộ business/ledger/outbox UoW; policy store vẫn tách DB
nghiệp vụ, nên đây không phải atomic commit xuyên hai store. Gọi lại cùng key
trả execution đã lưu thay vì chạy lại handler; intent đổi dưới cùng key bị từ
chối. Kết quả chỉ trả sau khi quyền `execution.read` riêng còn hiệu lực; mọi từ
chối trả đúng một câu `invoke refused`, không kèm chi tiết backend, không retry
mù và không có API đi tắt engine.

Bằng chứng: `tests/test_host_invoke.py` (commit xuyên module với observer câu
`UPDATE` có tenant/scope/version, tenant khác trùng key không đổi, replay không
chạy lại handler, thiếu claim invoke/đọc/field/display, revoke invoke/read/write
sau planning, authority unavailable tại gate cuối, rollback ledger/outbox,
sai scope, ref stale, handle giả, input tự khai và đóng phiên). Lượt OMP thật
nằm ở `tests/test_host_invoke_live.py` (chỉ chạy với
`CODOLOGY_HOST_INVOKE_LIVE=1`): login host, child OMP thật sinh query đơn hàng,
query ngân sách, invoke và replay cùng key; observer SQLite độc lập đối chiếu
state.

Giới hạn: đây là lát cắt Procurement/Finance tier-2 trên SQLite declared binding,
một session. `HostActionWorkflowToolset` có thể ghép invoke ngay, chờ quyết định
host riêng và resume exact pin qua Python host API; không phải transport, không
phải T13 hay support matrix, và không phải OS sandbox.

### Pending approval và pinned resume cho Action qua host Python

`codology.host.workflow.HostActionWorkflowToolset` ghép `HostBusinessToolset`
và `HostResumeToolset` cho phiên requester. `HostApprovalToolset` được bind
riêng vào session approver; hai host session có principal/tenant và policy live
khác nhau, nhưng contract action, provider, approval action và scope được host
kiểm là tương ứng. Invoke trả `AWAITING_APPROVAL` cùng execution/request key
sau khi quyền `execution.read` còn hiệu lực; approver đọc material intent và
fingerprint qua tool pending rồi decision dùng `ApprovalAuthorityProvider` của
phiên riêng. Không có business write ở bước ghi decision.

Tool resume nhận duy nhất `execution_id`: host đọc execution/decision từ
provider tin cậy, chọn `BoundAction` từ catalog exact đã pin trong
`ResumeContract`, xác nhận decision gắn đúng execution/approval/fingerprint,
đọc lại requester invoke và dependency grants, rồi reauthorize requester cùng
từng field write của plan recompute tại gate T04. `RecordedApprovalAuthority`
đọc lại role/permission hiện hành của approver ghi trên decision ngay trước
business commit. Quyền đọc kết quả vẫn là grant riêng; không có callback key,
principal, tenant, grant hay phiên bản pin nào nhận từ argument.

Đây là API Python nhúng chạy trong host trên file SQLite; không cần OMP/model,
service hay secret. Outbox chỉ là intent trong transaction, không được giao ở
đây. Kiểm hồi quy cụ thể ở `tests/test_host_workflow.py`: cùng Procurement–
Finance Action/handler qua fast invoke, wait, host approver riêng, reopen với
default mới và resume exact pin; observer SQLite độc lập so ledger và business
rows. Các vector thiếu pin và revoke field sau planning từ chối/rollback, không
thay bằng BreakGlass surface.

### Tra cứu execution và reconcile độc lập qua launcher/RPC

`codology.host.records.HostRecordToolset` đăng ký đúng một tool
`host_business_record` cạnh các tool nghiệp vụ khác qua cùng kênh H07. Agent
chỉ gửi `request_key`; action gốc, claim `execution.read`, tenant, requester và
scope đều do host chọn từ hợp đồng đã ghim và phiên đã bind, không lấy từ tool
args. Trước mỗi callback, host kiểm live operation `record` qua biên principal,
rồi gọi `reconcile` của engine trên provider/ledger thật. Tra cứu chỉ đọc:
không chạy lại handler, không ghi, không suy rollback; key không có bản ghi
đáng tin trả `UNKNOWN`. Mất quyền, sai scope/tenant/requester hoặc input tự
khai trả đúng một câu `record refused`, không kèm execution id hay chi tiết
backend, không có API đi tắt engine.

Bằng chứng: `tests/test_host_record.py` (reconcile sau khi thu hồi quyền invoke,
`UNKNOWN` không handler/write, invoke-only không đọc được, quyền bị thu hồi,
sai scope, tự khai tenant, requester/tenant khác, đóng phiên) đối chiếu SQLite
độc lập. Lượt OMP thật nằm ở `tests/test_host_record_live.py` (chỉ chạy với
`CODOLOGY_HOST_RECORD_LIVE=1`): login host, child OMP thật sinh hai callback
record (bản ghi đã commit và key vắng), rồi một callback record bị từ chối sau
khi thu hồi grant; execution đối chiếu bằng SQLite độc lập, không ghi, không
đọc/copy profile provider.

Giới hạn: chỉ lát cắt Procurement/Finance tier-2 trên SQLite declared binding,
một session; chưa có approval/resume, chưa phải T13 hay support matrix và
không phải OS sandbox. Port/profile OMP không bind được scope thì fail closed,
không lookup đặc quyền.


### Break-glass approval và resume qua launcher/RPC

`codology.host.approval.HostApprovalToolset` đăng ký `host_approval_pending` và
`host_approval_decide` cho một approver đăng nhập riêng. Pending kiểm live grant
`approval`, role `security_officer` trong **mọi** scope của approval, tenant,
deadline, quy tắc self-approval và bản ghi execution đang chờ, rồi chỉ trả
material intent có giới hạn (object/version, comparison, manifest digest) cùng
intent fingerprint. Decide tự lấy callback key từ approval đã lưu, kiểm lại
authority live qua `ApprovalAuthorityProvider` rồi để engine ghi decision và
attempt audit trong unit callback riêng; không có business write, outbox hay
effect nào ở bước này. Mọi từ chối trả đúng một câu `approval refused`.

`codology.host.break_glass.HostBreakGlassToolset` ghép bề mặt đọc với
`host_break_glass_invoke` và `host_break_glass_resume`. Invoke kiểm claim gốc
`access.grant`, claim con `session.record`, cả hai read grant và quyền hiển thị
`execution.read`; ref chỉ lấy từ handle đã lưu và request được đưa vào pending.
Resume chỉ nhận `execution_id`: callback key và approval ghim được suy từ bản ghi
ledger tin cậy, quyền của requester (root/nested/read/`execution.read`) được đọc
lại live, và quyền hiện hành của approver đã ghi nhận được đọc lại từ kho
authority trước khi resume đúng manifest đã ghim. Resume lại một execution đã
commit chỉ đọc kết quả đã lưu, không tạo thêm write hay outbox.

Bằng chứng: `tests/test_host_approval.py` (allow với callback/audit tách business
unit và đúng một commit/outbox; replay decision/resume; pending/decide thiếu
role/permission/scope, sai tenant, self, hết deadline, sai intent; thu hồi
requester theo từng claim, thu hồi approver, membership và authority store
không sẵn trước resume đều không commit). Lượt OMP thật ở
`tests/test_host_approval_live.py` (chỉ chạy với `CODOLOGY_HOST_APPROVAL_LIVE=1`):
login requester thật → pending, login approver riêng → pending + callback, rồi
login requester mới → resume; mọi state được đối chiếu bằng SQLite độc lập và
correlation không mang secret. Không đọc/copy/in profile provider.

Giới hạn: chỉ lát cắt break-glass trên SQLite declared binding; không giao
effect thật (relay không chạy), không phải PostgreSQL, T13 hay support matrix,
và không phải OS sandbox. Callback key/execution id/fingerprint chỉ ràng buộc
intent/idempotency, không phải credential.

### Policy hiện hành tại các cửa (host)

`tests/test_host_policy_gates.py` ghép các cửa đã có (`query`/resolve, invoke,
record/reconcile và approval callback/resume) trên cùng một nguồn authority
thật, session registry thật và provider/engine đã phát hành. Chuỗi allow chạy
từ `query → row.as_ref() → resolve → invoke` với grant đọc riêng và claim
gốc/con được kiểm live; record/reconcile dùng riêng `execution.read` và chỉ
đọc; break-glass dùng pending → callback của approver riêng → resume ghim
manifest. Thu hồi tại nguồn rồi thử lại với ref, cursor, request key, approval
hoặc quyền resume cũ đều bị từ chối bằng đúng một thông điệp, không trả
row/count/cursor/execution id hay lỗi backend; observer độc lập thấy handler
không chạy và không có ghi business, ledger hay outbox ngoài biên. Sai
tenant/scope/grant và kho authority không đọc được cũng bị từ chối mà không
dùng grant cũ đã cache.

Bằng chứng chốt là sáu lượt OMP thật ở `tests/test_host_policy_gates_live.py`
(chỉ chạy với `CODOLOGY_HOST_POLICY_GATES_LIVE=1`): model phát callback qua
launcher đã được cấp profile, thu hồi giữa các callback trong cùng lượt rồi
quan sát từng refusal; một lượt thu hồi role của approver sau decision rồi
resume bằng callback thật trả `DENIED` và observer SQLite độc lập xác nhận
decision/audit bằng 1, outbox/resume outcome bằng 0, business không đổi. Fixture
break-glass dùng chung ở `tests/host_policy_gates_live_support.py`. Không dựng
`Principal`, không policy mock và không frame tự tạo làm bằng chứng chốt; không
claim SLA thu hồi, cơ chế cache, IAM tổng quát, PostgreSQL hay OS isolation.

### Ghi audit nghiệp vụ tại điểm quyết định tin cậy

Host ghi một audit fact đã giảm lộ tại các biên quyết định tin cậy
(`codology.actions.audit`, lưu ở bảng `business_audit` cùng file DB nghiệp
vụ qua `codology.adapters.sqlite.audit`). Fact committed, waiting, decision
và resume được enlist trong cùng transaction với business write + ledger,
waiting record hoặc decision record; ghi không được thì abort toàn bộ
outcome nghiệp vụ (fail closed, không có commit không vết). Attempt bị
deny/reject/stale/unknown ghi fact riêng trên unit ngắn độc lập sau khi
unit nghiệp vụ đã discard/commit; refusal gốc giữ nguyên kể cả khi sink
chết. Function hoàn tất ghi fact `COMPLETED` trước khi phát giá trị; sink
chết thì từ chối phát. Replay cùng request key không tạo committed fact
thứ hai; `UNKNOWN` không bao giờ bị sửa tại chỗ — reconcile xác nhận
outcome bền thì append fact resolution mới supersede attempt `UNKNOWN`.
Từ chối invoke trước khi engine chạy (sau khi đã biết principal) và từ chối
tra cứu record trước khi reconcile tìm thấy bản ghi cũng ghi fact
`DENIED`/`UNKNOWN` với correlation hệ thống mới; từ chối hiển thị sau commit
không tạo thêm fact `DENIED`.
Cổng Library `ReturnLoan` cũng ghi một attempt `DENIED` khi quyết định invoke/read tại
đăng ký bị từ chối (actor là subject của session khi quyết định invoke lỗi),
trước khi engine chạy; từ chối do field-write mất hiệu lực ngay trước commit vẫn
là fact `DENIED` của engine. Provider bọc ngoài (ví dụ field-mapping trên layout
đã đổi tên cột) suy recorder từ provider SQLite bên trong qua
`recorder_for_provider`, và unit của nó ủy thác `record_audit` xuống unit bên
trong, nên commit trên layout FIELD cũng enlist committed fact cùng transaction
thay vì commit không vết.

Fact chỉ chứa allowlist: `execution_id`/`call_id` hệ thống làm correlation,
actor-ref là account id nội bộ, tenant, scope, exact
definition+version, decision/outcome class tách bạch, policy revision, và
chỉ cho committed fact: resource+key+version đã ghi trong ledger. Không có
payload, giá trị field, `request_key`/`callback_key`/`intent_fingerprint`,
credential, locator hay free-text. Quyền đọc audit của auditor là gate
riêng (`host_business_audit_read`): grant `audit`/`read` cho đúng
definition và mọi scope của contract, kiểm từ snapshot sống ở mọi trang
và mọi continuation; cursor buộc subject, tenant, definition, scope,
filter và tập grant liên quan đang sống, nên thu hồi/hết hạn giữa hai
trang từ chối continuation bằng đúng một thông điệp thô, không
row/count/cursor. Auditor đã được cấp mà tra correlation không thấy fact
trong phạm vi nhìn thấy — vắng, corrupt ở ứng viên thuộc phạm vi, hay
thuộc tenant/definition/scope khác — đều nhận một lớp
`EVIDENCE_MISSING` giống hệt nhau, không xác nhận sự tồn tại ở ngoài
phạm vi; trang corrupt không phát một phần. Lần đọc bị từ chối ghi một
attempt fact `DENIED` loại `audit_read` (best-effort, correlation hệ
thống mới) khi có recorder; lần đọc thành công không ghi gì. Quyền xuất
audit là grant và surface riêng (`host_business_audit_export`): grant
`audit`/`export` cho đúng definition và mọi scope của contract, không suy
từ quyền đọc, permission nghiệp vụ, correlation đã giữ hay cursor đọc
(export không nhận cursor). Selector do host cố định: tenant từ session
sống, exact definition+scope từ contract, trần số fact và trần khoảng
`occurred_from`..`occurred_to` (bao gồm hai đầu) của contract; caller chỉ
chọn tối đa một `correlation_id` hệ thống và/hoặc một khoảng thời gian bị
chặn đó, tự khai tenant/scope/definition/limit/cursor đều bị từ chối thô.
Xuất là một lần phát nguyên tử: sau admission, fact `STARTED` bắt buộc
(correlation là `export_id` hệ thống mới) ghi trước khi thu thập hay phát;
authority sống được kiểm lại trước mỗi trang quét nội bộ và ngay trước khi
phát, tập đầy đủ được thu thập và lọc lại đúng cùng visibility/allowlist
như audit-read, rồi fact `COMPLETED` bắt buộc ghi trước khi reply phát.
Mọi từ chối — thiếu/thu hồi grant, authority/store unavailable, ứng viên
corrupt, hay tập vượt trần — không phát fact nào, không tạo bản xuất một
phần; export đã started mà abort ghi fact cuối `FAILED`. Export bị từ chối
trước khi started ghi attempt `DENIED` loại `audit_export` (best-effort,
correlation hệ thống mới) khi có recorder. Fact `STARTED` của chính lần
xuất không nằm trong payload của lần đó; recording thất bại ở started hay
completed thì không phát bytes.
Wiring hiện tại: host invoke/record/approval/resume/Function contracts nhận
`audit_recorder` tùy chọn, audit-read contract nhận reader lọc theo
tenant/definition/scope cùng recorder tùy chọn cho denial, audit-export
contract nhận cùng reader lọc đó cùng recorder bắt buộc cho trace xuất;
example hosts chưa đăng ký toolset audit-read/audit-export, việc wiring là
lựa chọn composition của host cha. Example Library `ReturnLoan`, Procurement–Finance
fast approval và conditional-approval consumer suy recorder từ SQLite
provider. Provider không thuộc họ SQLite chưa có recorder: khi được wiring
recorder mà unit không enlist được fact bắt buộc, outcome bị từ chối thay
vì commit không vết.

## Lab enrollment for a durable resolver boundary

`codology.host.authority.resolver_trust` keeps resolver-host enrollment separate from the business database and the human `AuthorityStore`. The lab provisioner records stable host IDs, an exact namespace, an issuer's configured resolver audience, a distinct credential per host, expiration and revocation. A configured resolver endpoint authenticates both its own enrollment and the issuer credential on each locator delivery. It forwards the opaque locator to resolver work only after checking current enrollment, expiry, revocation, namespace and exact audience. The call carries no caller-asserted host ID, subject, tenant or audience.

```python
from codology.host.authority.resolver_trust import HostResolverBoundary, ResolverTrustStore

trust = ResolverTrustStore("resolver-trust.sqlite3")  # separate host-owned trust store
trust.initialize()
# A trusted lab provisioner enrolls stable issuer/resolver IDs with separate
# credentials and the configured namespace/audience before host startup.
resolver = HostResolverBoundary(
    trust,
    host_id="resolver-b",
    namespace="workspace-a",
    credential=resolver_credential,
)
value = resolver.receive(
    locator,
    issuer_credential=issuer_credential,
    resolve=resolve_from_host_owned_store,
)
```

Missing/unavailable trust, an unknown or wrong-role credential, wrong namespace/audience, expiry or revocation refuses before the resolver callback. The registry and boundary are an executable lab integration seam; they do not implement durable locator records, locator issuance, a network protocol, process isolation, production/IAM credentials, or a freshness SLA. The SQLite trust store is host-owned; business providers remain injected behind the host callback.

## Exact resolution of a durable locator

`codology.host.read.durable_resolver` binds a configured resolver to the host read authority, the durable store, the enrollment registry and a narrow exact-read port. `HostDurableLocatorResolver.resolve()` accepts only an opaque locator and the exact `DefinitionKey` the host selected. Before any business read it rechecks the resolver's own enrollment and audience, the store record's integrity and active lifecycle, the recorded issuer's current enrollment, the exact target definition/host namespace/tenant/scope, the configured pin reference and the current live read grant and field policy. It never constructs a `VersionedRef` from stored bytes and never searches, scans or retargets to find the record.

`codology.adapters.sqlite.exact_read.SQLiteExactReader` is that port for the file-backed profile: it selects only the key/version/tenant/scope columns plus the projected field names the live policy still allows, refuses an ambiguous tenant/key match or a mapping that no longer covers a selected field, and issues the row from the exact stored values. A projection field denied by the current policy is not read at all.

The resolved row is then the only source of the fresh in-process ref. The default revision mode is `exact`: a target whose observed revision advanced returns `DurableTargetStale` only after all current authorization checks passed. A `current` read is accepted only for a host-declared resource that explicitly allows it, never as an automatic refresh of state-sensitive intent.

`HostLinkReadToolset` exposes the same path as `host_link_durable_resolve` when it is constructed with a resolver, returning only the authorized projection; refusal text stays uniform, while an authorized stale target is reported separately. The session handle path re-executes the handle's saved route with the same per-node lifecycle proof as a page read before the exact provider read; it refuses when that route has no active path and never falls back to a route granted later. Cross-process restart and authorized-host transfer are not implemented here.

## Retirement có guard revision

`HostKeyRegistry` ghi tombstone host-owned cùng database nghiệp vụ SQLite. Host gọi `retire(entry, expected_revision=...)` với revision đã quan sát từ đúng row; provider phải chứng minh chính xác file và mapping gồm bảng, tenant, key và cột revision. Một transaction kiểm issuance đang active, tenant/target và revision hiện hành, rồi commit `retired` cùng revision tăng đúng một; các field nghiệp vụ không đổi. Revision stale, gọi lặp hoặc target không tồn tại bị từ chối, không đổi row hay issuance. Cùng API hoạt động với cột revision được remap; wrapper provider phải chuyển tiếp đủ mapping vật lý.

```python
registry.retire(entry, expected_revision=current_revision)
```

Retirement giữ row nghiệp vụ làm tombstone tham chiếu; nó không purge hay xử lý foreign key. Registry tiếp tục chặn key retired khỏi typed read và các bề mặt Link/handle/durable đã bind.
`purge(entry)` is a separate host-only operation for a retired key. It refuses while any real SQLite foreign key in the mapped database still has a child row for that exact tenant/key, including constraints declared `ON DELETE CASCADE`; the refusal leaves the business row, children, revision and registry state unchanged. The host must explicitly remove or otherwise resolve those relations first. Purge then deletes the mapped row and commits a durable `purged` tombstone in the same transaction. Reopening the registry preserves that state, and neither issuing the same key nor repeating purge can claim a later business row that happens to reuse it outside the host.

`create_atomically(entry, write)` is the creation counterpart: the caller's row write runs on the registry transaction connection first, then the `active` record is inserted, and both commit or roll back together. Any existing registry record for the exact key (active, retired or purged) and any existing mapped row refuse the call, so half-created state is never silently repaired; `issue()` keeps its separate idempotent bootstrap contract for existing callers.


## In-process Python reader

`codology.host.read.governed_read.GovernedReader` is the host-issued read surface for an in-process Python consumer. The host builds it from the already-bound `HostLinkReadToolset` and the session grant snapshot it obtained through its own policy, then gives the consumer only the reader. The consumer never supplies a grant, tenant, principal, provider, store or SQL statement.

```python
from codology.host.read.governed_read import GovernedReader

reader = GovernedReader(link_tools, grants)  # host-owned construction

page = reader.read(MEMBER, links=("loans", "book"), limit=10)
discovered = reader.read(MEMBER, target=BOOK, limit=10)
issued = reader.issue(MEMBER, operation_ref="workflow-issue-1", target=BOOK)
resolved = reader.resolve_durable(BOOK, issued.rows[0].locator)
session_row = reader.resolve(BOOK, page.rows[0].handle)
```

`read()` accepts exactly one of an explicit `links=` chain or a `target=` for unique discovery. Both `read()` and `issue()` share one route executor: before dedupe, predicate, count, cursor and locator issuance, it checks each node's host lifecycle claim against this SQLite file and registry schema and keeps only paths whose source, intermediates and terminal are active. Counts and cursors therefore follow only targets still reachable through an active path while retired business rows and foreign keys remain present. A route with no active path returns no rows or cursor and reports count zero when requested; an optional null edge only drops that branch. Missing/purged lifecycle state, a registry bound to another file, schema drift, dangling references, revoked live authority and failed route/mapping proof refuse the whole request rather than disappearing as retirement or optional absence. Previously issued handles and locators remain exact and are refused after retirement, never retargeted. `count=False` reports `None` instead of failing on both `read()` and `issue()`. `issue()` persists and returns opaque locators only for a currently authorized page. It requires the host workflow's `operation_ref`: reusing it retries the same operation and returns the same locators without a second record, while a new reference is an independent issuance operation. If the commit outcome is uncertain, no locator is returned; the issuer records the ambiguity durably and refuses every later reference for that row scope until the host calls `HostDurableLocatorIssuer.reconcile(operation_id)` from `pending_operations()`. The store commits that risk marker before any record and refuses before writing a record when the marker is not durable, so a restart still refuses reissuance through `pending_operations()` until `reconcile()` resolves the operation. If a store cannot keep that precommit invariant, the issuer additionally keeps the operation ids in-process and refuses reissuance there; that in-memory guard is not the durability mechanism. `resolve_durable()` rechecks live enrollment/trust, record lifecycle, exact target, tenant/scope, pin and read policy before the exact lookup and returns the fresh `VersionedRef`. `resolve()` covers the short-lived session handle path under the same key-lifecycle gate. `inspect()` lists only allowlisted tool names, exact `DefinitionKey`s and the durable capabilities of that host.
A session handle keeps the plan issued by its page: `resolve()` rechecks authority and the same per-node lifecycle proof on that saved plan before the exact read. Retirement of a source or intermediate, missing or drifted proof, and an alternative route granted later all refuse the handle; a surviving branch of the same plan still resolves the exact row and revision.

Failures are `codology.errors.CodologyError` with only coarse `code` and `phase`. `DENIED`/`read` is identical for hidden, absent, unauthorized and retired targets; `CONFLICT`/`read` is reported only after an authorized exact target's revision advanced; `UNSUPPORTED`/`read` means the host did not configure that durable mode, so no record is touched; `OUTCOME_UNKNOWN`/`read` means an issuance commit could not be confirmed and needs host reconciliation before any retry. Messages are fixed and carry no target, key, SQL, mapping, grant or policy detail. The reader is an embedded in-process surface; it does not implement a wire API, process isolation, cross-process restart or authorized-host transfer.

### Issuing the concrete Action Budget in the lab fixture

`examples.conditional_approval.durable_budget.ActionBudgetLocatorIssuer` is a host-internal Python seam for the selected Procurement–Finance Action. The host configures it with the existing durable issuer, host-owned exact Action pin catalog, Budget key registry and current session. Its only per-call input is the host workflow's `operation_ref`: the definition, `Budget@1.0.0`, tenant, scope and canonical fixture key are fixed by host wiring. It obtains a fresh `HostReadSnapshot`, checks the live Budget read grant and active lifecycle key, runs the existing typed query, and passes that query-issued `QueryRow` and same snapshot to the existing issuer. The store confirms issuance before the opaque locator is returned.

This seam accepts no caller-selected target, revision, grant, key, pin or SQL and does not add an OMP tool, query argument, query semantics or transport. Missing authority, retired/missing lifecycle state or an unavailable/mismatched Action pin refuses without an issuance record. An unconfirmed locator-store commit remains `OUTCOME_UNKNOWN`; the host must reconcile that exact operation before retrying. This is an embedded SQLite lab example, not a public API or deployment-closure claim.

### Invoking the concrete Action from a durable Budget in the lab fixture

`examples.conditional_approval.durable_budget.ActionBudgetDurableInvoker` is the host-internal Python entry that connects an issued locator to the same guarded Action gate used by handle-based invoke. The host configures it with the `HostDurableLocatorResolver`, the execution-bound `HostInvokeToolset` and the live session; the definition, pin reference, operation catalog, tenant and scope stay host-owned wiring. Its per-call input is the opaque locator, the order handle obtained from an authorized read and the ordinary business input. It registers no child tool and adds no OMP argument or input type.

Before the exact business read, the entry checks the Action invoke claims and both dependency read grants through the existing requester context. The resolver then rechecks record integrity, issuer/resolver enrollment, exact target, revision policy and the stored pin reference, verifies the trusted pin bytes and dependency closure, and invokes the host's `verify_operation` callback. That callback compares the verified operation identity/kind, the dependency source bytes and the write/call closure against the real `InvokeContract` binding and the linked definitions the engine will execute; a different Action revision, missing definition, changed bytes or mismatched closure refuses without a read, handler or fallback to a default pin.

After exact resolution, `HostInvokeToolset.invoke_durable()` accepts only a resolver-issued `VersionedRef` for the configured Budget definition, not a handle or caller-built ref. It composes the same invoke principal, writes and reads, and the engine still runs the guarded write plan, ledger, outbox and final live reauthorization in one unit. Revocation after planning therefore rolls back the whole unit; a stale exact revision refuses before dispatch; the order ref always comes from a fresh authorized handle. Refusal text is uniform and carries no locator, key, pin or protected value. This remains an embedded SQLite lab seam: it does not claim public API, wire protocol, trusted wheel/dependency deployment closure or production IAM.
