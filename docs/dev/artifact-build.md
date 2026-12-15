# Build artifact có provenance

[← Tài liệu developer](README.md) · [Profile và quyết định owner](profile-compatibility.md) · [Developer Contract](../official/design/developer-contract.md) · [Schema Evolution](../official/design/schema-evolution.md) · [Sổ quyết định](../../.agents/memory/decisions.md)

`codology.artifacts.build` dựng và kiểm artifact **tại chỗ** từ một revision nguồn đã ghim. Đây là bề mặt build/verify, không phải kênh publish, không ký và không tuyên bố hỗ trợ sản phẩm. Quyết định phân phối D2 được ghi trong [sổ quyết định](../../.agents/memory/decisions.md#2026-11-30-build-wheel-sdist-and-a-separate-ontology-artifact-with-external-provenance); phần còn lại của D2 (kênh thử, license, signing, quyền publish) vẫn là quyết định riêng.

Các liên kết vào `artifacts/` chỉ vị trí hồ sơ làm việc cục bộ tại worktree này; `artifacts/` không thuộc lịch sử công khai nên liên kết đó có thể không phân giải được trong bản clone mới và không phải bằng chứng truy cập được công khai.

## Đơn vị phân phối

| Artifact | Nguồn đã ghim | Version | Định danh |
| --- | --- | --- | --- |
| Wheel | `src/codology` qua Hatchling | từ `__version__` trong `__init__.py` | digest bytes, danh sách file, closure |
| Sdist | cùng revision nguồn | từ `PKG-INFO`, phải bằng wheel | digest bytes, danh sách file, closure |
| Ontology/handler | các module declaration do caller khai | độc lập với package | digest bytes, danh sách file, closure gồm package đã pin |

Ba artifact có version riêng: version package không phải version definition, và digest manifest pin không phải digest wheel. Hai candidate phải đến từ hai revision khác nhau; rebuild cùng bytes không được hứa bit-for-bit.

## Trường provenance

`ArtifactProvenance` ghi `format`, `kind`, `name`, `version`, `digest`, `revision`, `files` (đường dẫn tương đối + digest + kích thước) và `closure`. `write_provenance()` ghi record này sang file `.provenance.json` **ngoài** payload; `read_provenance()` đọc lại và từ chối field thiếu/lạ. `verify_artifact()` tính lại digest và danh sách file từ bytes artifact, so version bên trong artifact với provenance, rồi mới kiểm closure và các path bị cấm. Khi có nguồn tin cậy riêng, truyền `trusted_digest=` để so với digest đã tin; digest đi cùng payload không được dùng làm chứng thực. `toml` khóa dependency trong `uv.lock` là nguồn digest đáng tin ví dụ cho dependency runtime.

## Dependency closure

- Với wheel/sdist: `load_lock_closure()` đọc `uv.lock`, đi từ các `Requires-Dist` đã chọn (kể cả extras như `host`) qua mọi dependency bắc cầu, rồi ghi **toàn bộ** closure vào provenance. Mỗi component có tên chuẩn hóa, version khóa và digest từ lock; component gốc là `dependency`, component đi qua là `transitive`. Thiếu package, version hoặc digest hợp lệ là `MissingDependency`; pin khai khác version khóa là `VersionMismatch`. Digest là wheel khớp môi trường quan sát, nếu không có thì sdist của package đó; cả hai đều lấy từ lock, không lấy từ payload.
- Marker dependency được đưa vào closure một cách bảo thủ (mọi dependency khai báo), không đánh giá biểu thức marker Python; điều này tránh bỏ sót pin nhưng không phải cam kết đúng mọi implementation. `write_lock_requirements()` ghi `name==version` kèm **mọi** hash wheel/sdist từ lock cho từng component, cộng hash của wheel địa phương. `check_wheel_importable()` dùng file đó với `--require-hashes`, nên bản cài không tự ý lấy dependency ngoài closure.

## Admit bộ wheel local cho candidate

`codology.artifacts.candidate.admit_candidate()` nhận một candidate ref tường minh, provenance giữ ngoài wheelhouse và pin riêng cho từng wheel (root cùng toàn bộ closure của profile `[host]`). Hàm đối chiếu pin với closure chọn từ `uv.lock`, quét wheelhouse đúng một wheel cho mỗi distribution, từ chối wheel thiếu/thừa/trùng, sai Python/platform hoặc sai bytes, rồi kiểm root bằng `verify_artifact()`. Dependency không có provenance riêng được kiểm bằng digest pin và metadata name/version của wheel.

Khi admit, bytes đã kiểm được copy vào thư mục admission và `requirements.txt` được ghi bằng đường dẫn wheel đã admit kèm `--hash` của chính pin. Vì vậy thay đổi wheelhouse sau admission không làm đổi input của installer; admission lại từ wheelhouse đã đổi sẽ bị từ chối. Bước này không liên hệ index, không cài và không import candidate.

## Fail closed

| Tình huống | Kết quả |
| --- | --- |
| Revision nguồn hoặc module declaration vắng mặt | `MissingSource` |
| build không tạo đúng một wheel/sdist | `MissingSource` |
| Dependency hoặc dependency bắc cầu không có bản ghi/version/digest trong lock | `MissingDependency` |
| Version artifact, version pin dependency hoặc lock lệch | `VersionMismatch` |
| Bytes, file list hoặc trusted digest lệch | `DigestMismatch` |
| File secret, local, dev/test hoặc path tuyệt đối/thoát root | `ForbiddenFile` |

Không có fallback sang bản khác, `latest`, checkout editable hay nhóm dev khi một trong các điều trên xảy ra.

## Nội dung bị loại

`_reject_forbidden()` chặn `.git`, `.venv`, `__pycache__`, cache tooling, `tests/`, `test/`, `examples/`, `conformance/`, `experiments/`, `dist/`, `build/`, `.env`, khoá `.key/.pem/.p12/.pfx`, file `.local`, `test_*.py`, `*_test.py`, bytecode và path tuyệt đối hoặc có `..`. Kiểm này chạy khi ghi provenance và lại khi verify, nên artifact đã đổi cũng không hợp lệ hóa được.

## Hai revision và wheel từ sdist

Quy trình kiểm dùng hai bản nguồn đã ghim (B1/B2), mỗi bản ghi rõ `revision` và version:

1. `build_package(source, out, revision=..., lock_path=..., expected_version=..., extras=...)` → wheel, sdist và hai record provenance với closure đầy đủ; gọi `verify_artifact()` cho cả hai.
2. `build_ontology(src, module_paths, out, version=..., revision=..., closure=..., package=...)` → archive riêng, provenance riêng, `verify_artifact()`.
3. `rebuild_wheel_from_sdist(sdist, out, revision=..., expected_version=..., closure=...)` → giải nén sdist, build wheel, kiểm version và provenance; so sánh digest với wheel gốc để ghi nhận khác/giống, không dùng làm cam kết bit-for-bit.
4. `check_wheel_importable(wheel, env_dir, module="codology", expected_version=..., lock_path=..., extras=...)` → cài vào env sạch bằng uv với `--require-hashes`, import từ cwd ngoài cây nguồn, in đường dẫn import để đối chiếu.

Bằng chứng chạy thật của bản này nằm ở [worker artifact](../../artifacts/sprint-10/workers/S10-T06-A1.md), gồm digest B1/B2, closure, kết quả rebuild/import và các ca từ chối. [Artifact-gap A1](../../artifacts/sprint-10/workers/S10-artifact-gap-A1.md) sau đó publish sdist/ontology T06 và cặp B1/B2 có adapter vào một channel workspace-local hiện tại, pull cả 10 artifact từ blob bằng digest giữ ngoài payload, và rebuild hai sdist thành wheel trùng digest.

## Giới hạn

- Chỉ build và verify local; không publish công khai, không push/release, không ký, không chọn license hay thay đổi support matrix. Kênh thử bất biến và pull theo version/digest hiện được ghi ở [artifact-gap A1](../../artifacts/sprint-10/workers/S10-artifact-gap-A1.md), vẫn chỉ trong workspace và không phải kết quả release.
- Closure liệt kê pin và digest từ lock; việc resolver/installer tải đúng bytes và kiểm hash là trách nhiệm của bước cài đã khóa. Không suy ra support matrix từ danh sách pin này.
- Môi trường quan sát được ghi trong worker artifact (CPython, uv, OS/arch); không suy ra hỗ trợ ổn định cho Python/OS/driver khác.
- Không đọc `examples/`, `conformance/` hay checkout làm runtime dependency; artifact wheel chỉ chứa package đã khai trong cấu hình build.
- Không thay trạng thái kế hoạch hay thay quyết định owner khác.

## Liên kết

- [Cấu hình build](../../pyproject.toml) · [Module artifact](../../src/codology/artifacts/build.py) · [Module candidate](../../src/codology/artifacts/candidate.py) · [Test tập trung](../../tests/test_artifact_build.py) · [Test admission](../../tests/test_candidate_admission.py)
- [Profile, tương thích và quyết định owner](profile-compatibility.md) · [Cài đặt và môi trường](setup.md) · [Changelog](../../CHANGELOG.md)
