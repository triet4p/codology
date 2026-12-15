# Giải quyết revision đã pin từ artifact store

[← Tài liệu developer](README.md) · [Build artifact](artifact-build.md) · [Kênh artifact](artifact-channel.md) · [Cài sạch](clean-install.md) · [Consumer cũ qua version](consumer-compatibility.md) · [Rollout khi còn pending](rollout-pending.md) · [Quyết định và giới hạn](evidence-and-limits.md)

`codology.artifacts.revision_resolution` là bề mặt host để phân giải **một pin cụ thể** thành artifact đã xác minh trước khi handler chạy. Nó đọc bytes và closure từ artifact channel, không cần checkout của source đã pin. Resolution không sửa definition, không migrate dữ liệu và không thay pin đã lưu; rollback chỉ đổi đường phục vụ cho request mới.

## Hợp đồng tối thiểu

- `RevisionCatalog`: tập `RevisionRecord` đáng tin cộng với `default_revision`. `pin_for(revision)` tạo pin theo đúng tên đã cho; `new_request_pin()` **chỉ** được gọi khi tạo request mới. Không có `latest`/`newest`/`head` cho resolve hay resume.
- `RevisionPin`: revision, các `LogicComponent` root/child/effect/ontology kèm digest, và `Compatibility` bắt buộc. Pin là dữ liệu bền lưu cùng execution chờ.
- `Compatibility`: ba trục do host khai báo — `mapping`, `schema`, `codec`. Giá trị này không được suy từ payload artifact hay DDL; resolution chỉ so sánh bằng nhau.
- `ResolutionPolicy`: catalog, compatibility **đang hoạt động của môi trường phục vụ**, và `ArtifactSource`. Nguồn sản xuất là `ChannelSource`, dùng `pull()` với trust tách khỏi payload.
- `resolve(policy, pin)` trả `ResolvedRevision` sau khi kiểm: digest bytes của wheel/ontology, sự hiện diện và digest của từng component root/child/effect/ontology, và ba trục compatibility. `run_resolved(policy, pin, handler)` gọi handler **chỉ sau** `resolve()` thành công.

Một revision có đúng một component `root`. Mọi component trong pin phải có trong closure ontology đã pull với cùng tên, version và digest; component có trong bản lưu nhưng không có trong pin là closure mismatch. Không có nhánh tìm version gần nhất, không fallback sang revision khác khi pin thiếu.

## Pin bền cho execution chờ

`RevisionPin.document()`, `encode_pin()` và `decode_pin()` cho host một dạng lưu duy nhất cạnh pending: revision, ba trục compatibility và từng component root/child/effect kèm digest. `decode_pin()` trả `None` khi payload sai format, thiếu/thừa khóa, digest không hợp lệ hoặc revision là moving reference — host phải giữ record và báo refusal riêng, không được thay bằng default. Host cũng nên lưu digest của chính bytes pin và request key để phát hiện pin bị sửa hoặc gắn nhầm execution. Đường resume hai chiều, authority live, material reapproval và rollback không hạ schema được diễn tập trong [Rollout khi còn pending](rollout-pending.md).

## Tín hiệu vận hành

Mọi từ chối là `ResolutionRefusal` với `code` ổn định và `operator_line()` đã che dữ liệu nghiệp vụ:

| `code` | Nguyên nhân |
| --- | --- |
| `moving_version`, `unknown_revision`, `pin_drift` | Tham chiếu moving, không có record đáng tin, hoặc pin đổi contract so với record. |
| `missing_root`, `missing_child`, `missing_effect`, `missing_ontology` | Component được pin vắng mặt trong closure đã lưu. |
| `wrong_bytes` | Bytes artifact hoặc digest component không khớp trust/pin. |
| `closure_mismatch` | Tập component lưu khác tập pin (thừa/thiếu role). |
| `artifact_missing` | Không có artifact được admit cho đúng reference. |
| `incompatible_mapping`, `incompatible_schema`, `incompatible_codec` | Trục host đang hoạt động không phục vụ revision được pin. |

Các refusal này xảy ra trước handler: harness bằng chứng ghi `handler_calls = 0` cho mỗi ca. Không có CA nào trả `DENIED` nghiệp vụ thay cho lỗi artifact.

## Nhiều revision và sở hữu migration

D3: B1/B2 được phục vụ trong **process/env riêng**, route theo pin; default đổi cho request mới, không dùng `latest` cho resolve/resume; không hứa zero downtime hay hai wheel cùng module trong một process. Vì vậy `Compatibility` thuộc môi trường phục vụ và host chọn policy theo revision trong pin trước khi resolve.

D4: host sở hữu DDL và dữ liệu; migration đi theo expand → backfill → verify → contract. Resolution **không** thực hiện DDL, migration hay rollback; nó chỉ từ chối nếu mapping/schema/codec đang hoạt động không khớp pin. Rollback default không hạ schema, xóa ledger/lịch sử hay đổi pin đang chờ; khi đảo chiều không an toàn thì dừng hoặc forward-fix/restore theo quyền host.

## Giới hạn

- Trust anchor và catalog do host/kênh cung cấp ngoài payload; nếu nguồn tin cậy sai thì resolution không tự sửa được. Không có ký, license hay support matrix trong phạm vi này.
- Bề mặt resolution nằm trong source workspace như tooling host; các wheel B1/B2 đã build ở mốc trước không chứa module này. Bằng chứng chạy handler từ env cài non-editable riêng cho từng revision, không dùng checkout làm runtime dependency.
- Pin root/child/effect được xác nhận theo component trong closure ontology; fixture dùng module handler/behavior/primitives và package làm các component đó. Đây là phép gán role của fixture, không phải tuyên bố rằng đây là đồ thị Action nghiệp vụ.
- Compatibility là khai báo của host, không chứng minh hành vi tương đương; artifact khớp không suy ra mapping, codec, dữ liệu, policy hay driver khớp. Không chạy full suite, không đo latency/coverage/SLO.
- The current `RevisionPin` fixture does not pin a Python/driver dependency closure or public wire/ref outside process. The owner-approved design requires long-lived workflows to retain exact trusted artifact and dependency pins; a versioned runtime pin/API and that dependency-retention integration are not yet implemented. Resolution does not migrate schema, replay or resume; the host uses stored exact pins and the [pending rollout guide](rollout-pending.md).

Harness và evidence trong mục này là hồ sơ cục bộ tại worktree này: script không được track và không có trong bản clone mới, nên lệnh chỉ chạy được tại worktree đã có sẵn script; liên kết/path vào `artifacts/` không phải bằng chứng truy cập được công khai.

## Bằng chứng

Harness tái lập: `.venv/Scripts/python.exe artifacts/sprint-10/artifacts/resolution-evidence.py`; evidence tại `artifacts/sprint-10/artifacts/t09/evidence.json`. Kết quả worker: `artifacts/sprint-10/workers/S10-T09-A1.md`. Pin bền và rollout/rollback: `artifacts/sprint-10/artifacts/rollout-evidence.py`, `artifacts/sprint-10/artifacts/t13/evidence.json`, `artifacts/sprint-10/workers/S10-T13-A1.md`.
