# Bộ fixture test cho author

[← Validate và preflight](author-validation.md) · [Chạy kiểm tra](testing.md) · [Profile và tương thích](profile-compatibility.md)

`codology.author.testkit` là bề mặt **API Python nhúng, experimental** để author dựng pytest fixture cho một miền mới mà không sửa engine hay đọc internals. Mỗi fixture mô tả declarations, seed SQLite có thật, mapping/host do chính author khai và các scenario cần chạy. Runner trả từng scenario kèm trạng thái và lý do; nó không import pytest, không đăng ký plugin và không tự tạo backend giả.

## Ghép vào conftest của miền

```python
import sqlite3
from pathlib import Path

import pytest

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    ReadGrant,
    query,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.author.testkit import (
    AuthorCase,
    AuthorFixtureSpec,
    AuthorScenario,
    ScenarioName,
    check_equal,
    check_validation,
    fixture_runner,
)
from codology.declarations import Module, ObjectType
from codology.read.mapping import ResourceBinding

SAMPLE = DefinitionKey("guide.sample", "1.0.0")
PERMISSION = "guide.sample.read"


class Sample(ObjectType):
    identity = SAMPLE.identity
    version = SAMPLE.version
    label: str


class SampleModule(Module):
    identity = "guide.sample_module"
    version = "1.0.0"
    exports = (Sample,)


BINDING = ResourceBinding(
    SAMPLE.identity,
    SAMPLE.version,
    "samples",
    ("label",),
    tenant_column="tenant",
    scope_column="scope",
)


def seed_database(directory: Path) -> Path:
    database = directory / "guide.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE samples (id TEXT NOT NULL, tenant TEXT NOT NULL, "
            "scope TEXT NOT NULL, label TEXT NOT NULL, version INTEGER NOT NULL, "
            "PRIMARY KEY (tenant, id))"
        )
        connection.execute(
            "INSERT INTO samples VALUES ('S-1', 'tenant-guide', 'scope-guide', 'atlas', 1)"
        )
    return database


def check_query(case: AuthorCase) -> str:
    principal = Principal("reader", "tenant-guide", frozenset({PERMISSION}))
    grant = ReadGrant(principal.identity, SAMPLE, principal.tenant, ("scope-guide",), PERMISSION)
    provider = SQLiteProvider(case.require_database(), "sqlite:guide", (BINDING,))
    page = query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=SAMPLE,
        target=Sample,
        order=OrderBy("label"),
        count_requested=True,
    )
    check_equal(tuple(row.key for row in page.rows), ("S-1",), "typed_query keys")
    return "one authorized row"


SPEC = AuthorFixtureSpec(
    name="guide",
    declarations=(ModuleDeclarations(SampleModule, (Sample,)),),
    scenarios=(
        AuthorScenario(ScenarioName.VALIDATION, check_validation),
        AuthorScenario(ScenarioName.TYPED_QUERY, check_query),
    ),
    seed=seed_database,
    bindings=(BINDING,),
    provider=Provider("guide-db", "sqlite", frozenset()),
)


@pytest.fixture
def author_checks(tmp_path: Path) -> object:
    return fixture_runner(SPEC)(tmp_path).assert_ok()
```

`fixture_runner(spec)` trả một callable nhận thư mục làm việc; author tự quyết định tên fixture và cách gọi `assert_ok()`. `run_author_fixture(spec, workspace)` là đường gọi trực tiếp khi không dùng pytest. `AuthorFixtureSpec` từ chối scenario runtime khi thiếu seed SQLite thật, và từ chối preflight khi thiếu binding/provider do host khai.

## Scenario và bằng chứng

| Scenario | Bằng chứng |
| --- | --- |
| `validation` | Load → Link → Snapshot của đúng nhóm declarations; không mở DB, không gọi handler. |
| `preflight` | Mapping versioned khớp DDL/key/tenant/FK/capability của một file cụ thể; chỉ đọc metadata schema. |
| `typed_query` | Page có kiểu, count của toàn tập và quan sát độc lập không đổi sau khi đọc. |
| `function` | Một Function success và một refusal đúng loại khi thiếu quyền invoke. |
| `action_success` | Một commit có guard, kết quả đúng và state/ledger do observer độc lập đối chiếu. |
| `action_denied` | Không có quyền invoke thì không execution, không write, state giữ nguyên. |
| `action_rollback` | Ref stale hoặc world đổi trước commit bị từ chối; không write hay ledger mới. |

Mỗi scenario runtime nhận một file seed **mới**, nên success/deny/rollback không nhìn thấy write của nhau. Scenario check là hàm do author viết bằng API public (`query`, `call_function`, consumer/engine của chính miền) và nhận `AuthorCase` chứa validation, preflight và đường dẫn file. Các helper `check`, `check_equal`, `check_raises`, `check_validation`, `check_preflight` tạo reason ổn định thay vì assertion trần.

`AuthorTestOutcome` có `passed`, `failed`, `not_run`, `summary()`, `result(name)` và `exit_code`: `0` khi mọi scenario đã chạy và đạt, `1` khi có scenario sai kỳ vọng, `2` khi có scenario không hội đủ điều kiện chạy. `assert_ok()` nêu rõ từng scenario tại lý do; `require_failure(scenario, reason)` dùng cho ca cố ý sai để xác nhận **chỉ** scenario đó fail và **đúng** lý do, không phải lỗi setup hay fallback. Khi validation không xong, scenario runtime chuyển thành `not_run` kèm `phase:code` của diagnostics.

## Miền thứ hai và giới hạn

Hai fixture độc lập trong [`tests/test_author_testkit.py`](../../tests/test_author_testkit.py) dùng chung runner: Procurement/Finance có typed query, Function, Action success/deny/rollback trên SQLite có thật; clinic chỉ thêm declarations, binding và seed của riêng mình cho typed query và Function. Cả hai không sửa engine và không gọi thành phần nội bộ. Ca cố ý đổi kỳ vọng key của query chứng minh runner fail đúng scenario `typed_query` với reason `typed_query keys`, trong khi các scenario còn lại vẫn đạt.

Backend giả có thể dùng cho logic tĩnh/pure (ví dụ Function không có `reads`), nhưng **không** được dùng làm bằng chứng transaction, rollback, portability hay authority. Preflight xanh không chứng minh deploy, compatibility, PostgreSQL product adapter, artifact đã publish hay consumer ngoài process. Đây không phải CLI, wire format hay hợp đồng API ổn định theo D1; xem [profile và tương thích](profile-compatibility.md) để biết nhãn experimental.
