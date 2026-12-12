# Sprint 44 — Hoàn thiện quickstart và chạy từ bản cài sạch

## Mục tiêu

Developer mới đi từ cài Codology đến tạo, đọc lại và gửi lại đơn an toàn bằng `uv run python -m examples.replenishment`, với chẩn đoán dễ hiểu nếu thiết lập hoặc ghi thất bại.

**Phụ thuộc:** [S41](sprint-41.md) có fixture/đọc, [S42](sprint-42.md) có quyết định, [S43](sprint-43.md) có ghi/đọc lại/replay đã qua các gate được giao. Tái dùng phương pháp cài non-editable và xác nhận import origin từ [S35](sprint-35.md), không chạy lại whole harness M3. Quy ước worker: [`AGENTS.md`](../../AGENTS.md).

## Tiêu chí nghiệm thu

1. Quickstart từ gốc checkout mô tả môi trường uv mới với `uv sync --locked --no-dev`, seed DB trước, chạy `read` → `decide` → `order` hai lần với cùng `request_key`; lệnh demo đặt dưới `uv run python -m examples.replenishment` (dùng `--locked --no-dev` cho đường sạch). Kiểm `docs/dev/replenishment-quickstart.md` và đường dẫn từ README. Không cần service, host extra, IAM, approval, backend SDK, credentials hay thao tác sửa core/config.
2. Trên cùng revision ứng viên, build wheel (`uv build --wheel --out-dir .tmp/replenishment/dist`), cài non-editable vào env Python 3.13 mới (`uv venv` rồi `uv pip install --python <python-của-env-mới> <wheel-ứng-viên>`), stage example cùng revision ở một cwd ngoài checkout do Main cấp, chạy bằng interpreter của env đó. Nếu dùng vùng staging trong scratch repo theo quyền hiện có, không dùng gốc checkout/`src` để import, giữ cwd staging biệt lập và ghi rõ phạm vi bằng chứng. `pyproject.toml` chỉ đóng gói `src/codology`; lấy example/fixture từ checkout của đúng revision, không giả định wheel chứa example và không mở rộng wheel/toolchain. Không dùng `PYTHONPATH` trỏ về `src`; kiểm `codology.__file__` trỏ vào env đã cài, ghi wheel digest, revision và Python version. Dùng cùng entry point example để seed/đọc/tính/tạo/đọc lại/replay; cùng oracle số lượng/ID/ledger như S41–S43. Trên file riêng xác nhận lỗi ghi không báo success.
3. Với file DB thiếu/sai schema hoặc ghi bị từ chối, CLI trả mã lỗi khác 0, chỉ đúng bước lỗi và gợi ý cách xử lý phù hợp; không in secret, không đưa hướng dẫn retry mù cho `UNKNOWN`, không lẫn lỗi ghi và lỗi đọc lại sau khi commit. `vài phút` là mục tiêu trải nghiệm từ roadmap, không đặt ngưỡng thời gian cứng chưa được owner duyệt.

## Atomic tasks

`[ ]` pending / `[~]` đang làm / `[x]` xong. **L**: xác minh tập trung, không review/checkpoint bắt buộc; **L+R**: thêm review bằng chứng độc lập trước khi đóng, không checkpoint. Commit Light chỉ khi Main được cấp quyền riêng, sau PASS nếu có review; không push. Review mặc định hai vòng, chỉ Main có thể cấp vòng ba có căn cứ và giới hạn; dừng xin quyết định owner nếu hết vòng không PASS.

- [ ] **S44-T01 · Chẩn đoán lỗi tại biên CLI — L.** **File:** `examples/replenishment/__main__.py`. **Vào:** S43 đã xác nhận các outcome thực và hành vi đọc lại. **Ra:** message ngắn, có bước lỗi và hướng xử lý cho file/binding không hợp lệ, ghi bị từ chối, outcome chưa rõ và lỗi đọc lại sau commit; giữ nguyên ngữ nghĩa engine, không catch-all. **Bằng chứng:** chạy ca file thiếu, schema không tương thích, ghi thất bại và một lỗi readback có kiểm soát; kiểm exit code, message phân biệt đúng và trạng thái DB nếu đã commit.
- [ ] **S44-T02 · Một đường onboarding hoàn chỉnh — L.** **Files:** `docs/dev/replenishment-quickstart.md`, `docs/dev/README.md`, `README.md`, `CHANGELOG.md` (Unreleased). **Vào:** T01 chốt lệnh và lỗi quan sát được. **Ra:** README dẫn thẳng tới guide, guide mô tả install → declare/bind → read → decide → order/readback → replay và file kiểm; ghi giới hạn profile và ghi chú user-facing theo quy ước repo. **Bằng chứng:** từng lệnh có đầu vào/expected output, ghi lại cách tái dùng đúng DB/key và cách tách lượt mới; không trình bày đây là release, support matrix hoặc quy trình xin quyền.
- [ ] **S44-T03 · Nghiệm thu hành trình trên bản cài sạch — L+R.** **Scope:** không đổi mã nguồn hoặc tài liệu; bằng chứng ở `artifacts/sprint-44/`, dùng `docs/dev/replenishment-quickstart.md` và đúng các file `examples/replenishment/` đã bàn giao. **Vào:** T02 hoàn tất và revision ứng viên xác định. **Ra:** một lượt kiểm quickstart checkout mới và một lượt không dùng editable install, tái hiện các tiêu chí trên từ dữ liệu mới. **Bằng chứng:** command/exit, revision, wheel digest/import origin, output read/decide/commit/readback/replay và đối chiếu độc lập DB cho ca thành công/replay/lỗi; review độc lập trên đúng candidate. Nếu không tách được import khỏi checkout hoặc hành trình không đạt, không đóng P0.

## Quyết định và blocker

- Kiểm trước khi chạy candidate cách stage đúng example/SQL cùng revision mà không kéo root/`src` vào import path. Main cấp scope cho vùng staging nếu cần nằm ngoài repo; không mặc định tự ghi ra ngoài. Nếu packaging hay phụ thuộc làm cô lập thất bại, worker báo bằng chứng cho Main; không sửa `pyproject.toml`, lockfile hay thay môi trường kiểm bằng venv đã có.
- Cutover: quickstart trỏ về entry point và fixture duy nhất `examples.replenishment`; không phát sinh runner P0 lâu dài hay retire example/runner kiểm M2/M3. Chỉ evidence của candidate này chứng minh journey này.
- PostgreSQL và Databricks để P1; host service, IAM, approval, production effects và OD-M4/M5/M6 ngoài phạm vi. Kết quả là bằng chứng Developer Preview cục bộ, không phải quyền pilot, phát hành hay production.
