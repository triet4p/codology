# Rollout và rollback khi còn execution chờ

[← Developer documents](README.md) · [Resolution pin](revision-resolution.md) · [Consumer qua version](consumer-compatibility.md) · [Migration schema](schema-migration.md) · [Bằng chứng, quyết định và giới hạn](evidence-and-limits.md) · [Consumer Contract](../official/design/consumer-contract.md) · [Schema Evolution](../official/design/schema-evolution.md)

Trang này mô tả **diễn tập** hai chiều B1 → B2 → B1 khi vẫn còn execution `AWAITING_APPROVAL`. Đây là bằng chứng trong workspace, không phải support matrix phát hành, không phải cam kết PostgreSQL, wire format hay zero downtime.

## 1. Pin bền và đường phục vụ

Host lưu một pin chính xác cạnh execution chờ, không lưu “default” hay `latest`:

- `RevisionPin.document()`, `encode_pin()` và `decode_pin()` cho một dạng bền duy nhất; decode trả `None` khi pin bị sửa, sai format, thiếu trục compatibility hoặc dùng revision moving.
- Host ghi pin cùng request key, revision và digest của chính bytes pin. Khi resume, host kiểm digest pin, đối chiếu request key với ledger, giải pin bằng `resolve()`, rồi mới chạy handler trong environment của revision đã pin.
- Default chỉ dùng cho **request mới**. Replay/resume không đọc default; nếu pin thiếu hoặc không hợp lệ, host dừng và giữ nguyên pending.
- Artifact channel và trust anchor do host chọn; một channel không nằm trong allowlist bị từ chối trước resolution.
Owner-approved requirement: a long-lived pending workflow keeps exact trusted artifacts and dependency closure available until it no longer needs them. This design does not choose a fixed retention duration, and this S10 rehearsal does not prove automatic pin-to-channel retention or a universal dependency-pin format. It also does not make `RevisionPin` a durable object reference: long-lived identity resolution is a separate host contract, while an OMP session handle still expires on restart.

Handler/closure của B1 và B2 khác nhau **quan sát được**, không chỉ khác version string. Diễn tập dùng một package handler được pin trong ontology artifact: B1 có ngưỡng phê duyệt `100000`, marker effect `b1`, reserve delta `0`; B2 có ngưỡng `200000`, marker `b2`, reserve delta `1`. Vì vậy chạy nhầm revision làm thay đổi threshold, marker trong outbox hoặc số dư budget, không thể che bằng version/digest.

## 2. Chuỗi đã chạy

Một DB SQLite bền, hai tenant, key trùng giữa tenant, Link 0/1/n, revision và canary vật lý; observer đọc bằng kết nối `mode=ro` riêng. Mọi bước chạy trong process mới của environment đã cài.

1. **B1 pending:** tạo `AWAITING_APPROVAL` không business write, không outbox, không transaction mở; lưu pin B1, request key và intent. Bind preflight B1 xanh.
2. **Additive khi pending:** product migration thêm cột nullable `memo`, marker `data-v2`, giữ logical rows, ledger/pin/canary. Case breaking riêng bị phân loại/refuse (`definition_version_changed`) trên bản sao; live file không đổi.
3. **Restart + default B2:** B1 pending, pin và ledger không đổi; replay cùng key/intent trả cùng execution, cùng key khác intent bị `DENIED`; response/ref của consumer B1 vẫn như baseline.
4. **Authority live:** resume thiếu quyền requester hoặc approver trả `DENIED`, không ghi. Đổi material intent (amount) mint approval mới với callback/fingerprint mới; callback cũ không commit được; approve mới rồi resume commit **đúng một lần**.
5. **B1 commit:** chạy đúng business B1 (threshold `100000`, marker `b1`, budget reserve đúng amount), một outbox, một ledger `COMMITTED`; replay resume deduplicated.
6. **Pending B2:** tạo và approve dưới default B2. Rollback default về B1, restart. Resume B2 bằng pin B2 chạy business B2 (threshold `200000`, marker `b2`, reserve delta `1`); request mới đi B1.
7. **Rollback không viết lại lịch sử:** ledger/outcome/outbox/business row của B1 không đổi; marker schema vẫn `data-v2`; rollback point là file thật, không có reverse migration tự động.
8. **Thiếu/sai:** lần lượt thiếu pin, pin sai digest, pin của execution khác, pin không decode được, thiếu root/child/effect, sai bytes, closure thừa, artifact thiếu, channel không được phép và mapping/schema/codec không tương thích. Tất cả dừng trước handler/write, giữ `AWAITING_APPROVAL`, cho operator mã riêng và consumer chỉ nhận một refusal chung. Khôi phục pin/artifact/channel thì resume đúng B1 và replay không nhân bản.

## 3. Tín hiệu vận hành

| `operator_code` | Nguyên nhân |
| --- | --- |
| `missing_pin`, `invalid_pin`, `pin_digest_mismatch`, `pin_scope_mismatch` | Không có pin, pin không hợp lệ, bytes pin đổi, pin không thuộc execution/request key. |
| `missing_root`, `missing_child`, `missing_effect` | Component được pin vắng trong record/closure. |
| `wrong_bytes`, `closure_mismatch` | Bytes/digest component sai hoặc tập component lưu khác pin. |
| `artifact_missing`, `source_not_allowed` | Artifact không được admit hoặc channel không nằm trong allowlist. |
| `incompatible_mapping`, `incompatible_schema`, `incompatible_codec` | Hợp đồng đang phục vụ không khớp pin. |
| `moving_version` | Pin dùng `latest`/moving reference. |

Refusal xảy ra trước handler: evidence ghi `runner_launched = false` (trừ ca chạy nhầm environment, nơi runner tự từ chối trước engine) và snapshot độc lập không đổi. Consumer chỉ thấy “the execution cannot be resumed now.”.

## 4. Tái lập và giới hạn

Dòng pytest là check bền; harness sprint-10 và các đường evidence/worker trong mục này là cục bộ tại worktree này (script không được track, không có trong bản clone mới).

```text
.venv/Scripts/python.exe artifacts/sprint-10/artifacts/rollout-evidence.py
.venv/Scripts/python.exe -m pytest -q tests/test_revision_resolution.py
```

Evidence: `artifacts/sprint-10/artifacts/t13/evidence.json`; harness `artifacts/sprint-10/artifacts/rollout-evidence.py`; handler runner `artifacts/sprint-10/artifacts/rollout_app/runner.py`. Kết quả worker: `artifacts/sprint-10/workers/S10-T13-A1.md`.

- The S10 rehearsal is bounded to SQLite file-backed, one host and in-process workflow execution; it does not prove PostgreSQL, a wire ref/value, 2PC or zero downtime. This evidence boundary does not remove the separate owner-approved durable-identity design requirement.
- Physical remap và breaking representation đã có evidence riêng ở các guide migration; trang này dùng additive nullable và phân loại breaking, không thay hai bài đó.
- Artifact B1/B2 dùng wheel codology đã build ở mốc trước, cộng handler/ontology artifact của diễn tập; không tuyên bố package index công khai, ký, license hay support matrix.
- Compatibility là khai báo host; witness business chỉ chứng minh handler/closure được pin thực sự chạy, không chứng minh mọi hành vi nghiệp vụ tương đương.
- Pending pin do host lưu và bảo vệ; nếu host tự sửa cả pin lẫn digest thì resolution không thể phát hiện thay thế có chủ đích.
