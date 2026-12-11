# S40-T03-A1 · Provenance draft + chuỗi build exact (PREP ONLY)

- **Task / attempt / agent:** S40-T03 / S40-T03-A1 / `S40T03Build` (silver-task)
- **Route:** L+R prep (review độc lập cycle S40-T03-C1, rồi worker commit + push sau PASS)
- **Trạng thái:** DRAFT — không publish, không ký, không tuyên bố policy/channel/license/support nào. Mọi quyết định đó chờ OD-M6-02.
- **Base (exact source revision):** `c1564ecc583203d5cc7c4510080f79dfaaf16d85`
- **Evidence chạy được:** `S40-T03-A1-build-evidence.py` (+ `.log`) → 11/11 case PASS, exit 0; máy đọc được tại `S40-T03-A1-build-manifest.json`; SBOM draft tại `S40-T03-A1-sbom-draft.json`.

## Nguồn exact và build input

Source được trích bằng `git archive <revision>` từ commit object (không dùng worktree bẩn hiện tại), rồi build trong cây đã trích. Digest các build input chính (từ bản đã trích, không phải worktree đang sửa):

| Build input | SHA-256 |
| --- | --- |
| `pyproject.toml` | `sha256:0dce869dfbf065ab0ecf15def12b3f1db047919f07beb0f0d5c9bba220f00862` |
| `uv.lock` | `sha256:a5711c4ae43c00e5f3548a36c0ab5f0feb3cdfdc5a5b5256f18a41fe4c7be168` |
| `src/codology/__init__.py` | `sha256:bb07ee02831761e8f6c102313854ce52a13a6cb0a805ef9e445d7f14c4832a7b` |

Version lấy từ `__version__` trong artifact: `0.1.0` (khớp cả wheel METADATA và sdist PKG-INFO).

## Artifact đã build

| Artifact | File | SHA-256 | Số file trong artifact |
| --- | --- | --- | --- |
| wheel | `codology-0.1.0-py3-none-any.whl` | `sha256:7abd4b882378b2deba097b295e8122708a23b108d69fee91fe14497e57c07517` | 153 |
| sdist | `codology-0.1.0.tar.gz` | `sha256:79d2b9dd9bf1efdf156187d2f1d2001d16a6b3388e4eeebe21f9974ec9f3bcd4` | 929 |

- Wheel build hai lượt bằng lane wheel-only có sẵn (`build_root_wheel`: `uv build --wheel --offline`) cho digest giống hệt nhau; inventory từng file (path/digest/size) nằm trong manifest.
- Digest wheel trùng khớp digest đã ghi ở S38-T01 tại revision `bff84cb` (`sha256:7abd4b88…07517` trong `artifacts/sprint-38/workers/S38-T01-A1.md`) — quan sát nhất quán, không phải bằng chứng độc lập mới.
- **Sdist không được admit:** sdist mặc định của hatch chứa cả cây dev (`tests/`, `conformance/`, `examples/` — 929 file) nên bị chính provenance policy hiện có từ chối (`ForbiddenFile: artifact carries a disallowed path: codology-0.1.0/conformance/__init__.py`; `build_package` cũng từ chối vì cùng lý do). Sdist ở đây chỉ được ghi inventory/digest như đầu ra build, **không** là artifact được phép phát hành. Chính sách sdist (loại cây dev khỏi sdist hay chỉ phát wheel) là GAP OD-M6-02 bên dưới — draft này không tự sửa `pyproject.toml` vì source phải giữ exact theo revision đã pin.

## Dependency closure (`[host]`) và SBOM draft

Closure khóa theo `uv.lock` cho extra `host` (root wheel không có runtime dependency mặc định):

| Thành phần | Version | Loại | SHA-256 (theo lock) |
| --- | --- | --- | --- |
| `argon2-cffi` | `25.1.0` | dependency | `sha256:fdc8b074db390fccb6eb4a3604ae7231f219aa669a2652e0f20e16ba513d5741` |
| `argon2-cffi-bindings` | `26.2.0` | transitive | `sha256:d2d4ae065e7cce4b286d3eb7c59128bfd11f8e407863b88629e9d391b864a3df` |
| `cffi` | `2.1.1` | transitive | `sha256:1aa5645c30469b09530c4ebca77ebf8f17618293c58f8549cb1a543a50236e7d` |
| `pycparser` | `3.12` | transitive | `sha256:a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e` |

SBOM draft (`S40-T03-A1-sbom-draft.json`, CycloneDX 1.5) sinh từ đúng `uv.lock` đã pin: 44 component (toàn bộ package trong lock), 4 component của closure `[host]` được đánh dấu `scope: host-closure`, còn lại `lock-other`. Đây là bản kê chuẩn bị, không phải attestation hay tuyên bố tuân thủ định dạng/chính sách nào.

## Clean-install và integrity trước admission

Theo đúng lane S38-T01 (non-editable, hash-pin, child origin), dùng nguyên machinery hiện có (`admit_candidate` + `install_candidate`, không tạo installer mới):

- Admission chỉ nhận đúng 5 wheel đã pin (root + 4 closure); wheelhouse được dựng từ các wheel khớp digest trong lock.
- Bản sao wheel bị lật một byte bị từ chối tại `verify_artifact` (`DigestMismatch`) và tại admission trước khi destination được tạo.
- Cài sạch vào env mới ngoài cây import của checkout (`uv pip install --no-index --no-build --require-hashes` qua seam hiện có); child `-I` từ cwd consumer ngoài checkout xác nhận: `codology.__file__` nằm trong `site-packages` của chính env, `__version__ == 0.1.0`, `codology.declarations` import được, inventory phân phối đã cài khớp đúng 5 wheel đã admit (codology 0.1.0, argon2-cffi 25.1.0, argon2-cffi-bindings 26.2.0, cffi 2.1.1, pycparser 3.12).
- Toàn bộ scratch (env, wheelhouse đã admit, source đã trích) bị gỡ ở teardown (`removed` trong manifest); artifact build không được giữ lại trong repo và không được commit.

## Sổ GAP chờ OD-M6-02 (không điền thay owner)

| Mã | Nội dung chờ quyết định |
| --- | --- |
| OD-M6-02-license | License và điều khoản công bố artifact |
| OD-M6-02-channel | Kênh phát hành, đặt tên/version pin, retention |
| OD-M6-02-signing | Ký/attestation: authority, định dạng, nơi lưu digest tin cậy |
| OD-M6-02-policy | Chính sách dependency/provenance/SBOM bắt buộc khi admission của kênh phát hành |
| OD-M6-02-sdist | Chính sách sdist: loại cây dev (`tests/`/`conformance/`/`examples/`) khỏi sdist hay chỉ phát wheel — hiện tại sdist mặc định bị provenance policy hiện có từ chối |
| Publish | Chưa publish artifact nào trong task này; build/rehearsal nội bộ không đồng nghĩa publish |

## Giới hạn của draft này

- Provenance ở đây là bản ghi chuẩn bị gắn revision/digest/inventory/closure, **không** phải attestation đã ký và không khẳng định chuỗi build “đáng tin” theo nghĩa chính sách phát hành.
- Clean-install chỉ chứng minh trên host hiện tại (Windows, Python 3.13) với closure `[host]`; profile PostgreSQL (`[postgres]`) và các nền tảng khác thuộc S40-T04/ma trận T01, không suy ra từ đây.
- Wheelhouse dependency dùng lại thư mục local có sẵn `.tmp/dependency-wheelhouse` (các wheel được đối chiếu digest với `uv.lock` trước khi dùng); draft không mô tả cách tái tạo wheelhouse đó.
