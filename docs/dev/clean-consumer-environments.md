# Môi trường author và consumer tối thiểu cho lát cắt 1.0

[← Tài liệu developer](README.md) · [Hồ sơ lát cắt tối thiểu](replenishment-slice-profile.md) · [Kiểm kê cấu trúc công khai 1.0](ir-scope-inventory.md) · [Tiêu thụ bản địa](../next-roadmap/native-consumption.md) · [Sprint 61](../sprint-plans/sprint-61.md)

**Bản chất:** quyết định môi trường tối thiểu và cách chứng minh consumer sạch (không Python) cho S64–S66. Tài liệu này không cài toolchain, không tuyên bố hỗ trợ mọi OS/browser, và không chứng minh SDK đã chạy — khả năng môi trường trên máy dev chỉ là dữ kiện chọn điểm bắt đầu.

## 1. Profile kiểm Python (author) theo repo

Bước tạo gói IR/domain **có Python** — đây là phía tác giả, không phải consumer:

| Thành phần | Giá trị hiện hành | Nguồn |
|---|---|---|
| Python | `>=3.13` (máy dev đang có 3.13.17) | `pyproject.toml:requires-python` |
| Quản lý môi trường | `uv sync --locked`; mọi pin nằm trong `uv.lock` | `docs/dev/setup.md`, `AGENTS.md` |
| Cổng kiểm | pytest, Pyright strict, Ruff 0.17.6 (repo) | `.github/workflows/regression.yml` |
| Đầu ra tác giả | gói IR JSON + mã nguồn domain sinh ra (Rust/TS), đóng gói không kèm interpreter | [native-consumption §4](../next-roadmap/native-consumption.md) |

Ranh giới: Python chỉ xuất hiện ở bước author (Load/Link → IR → generator). Mọi bước từ gói bàn giao trở đi phải chạy không cần Python; §4 định nghĩa phép chứng minh cho cả ca thành công và ca lỗi.

## 2. Môi trường Rust tối thiểu (consumer)

| Mục | Chọn tối thiểu | Cơ chế ghim | Trạng thái |
|---|---|---|---|
| Toolchain | Rust stable qua `Cargo` (máy dev có cargo/rustc 1.100.0 ngày quan sát) | `rust-toolchain.toml` + `Cargo.lock` trong fixture consumer từ S64 | MSRV chưa chốt — không suy ra từ máy dev |
| Build | `cargo build`/`cargo test` trên gói domain đã sinh + SDK đọc IR | Không `build.rs`; cấm hook gọi Python (kiểm kê ở §4) | — |
| Chạy | binary/test harness đọc IR JSON bàn giao | entrypoint không nạp checkout tác giả, không gọi dịch vụ | — |

Không tuyên bố hỗ trợ mọi OS/triple; S64 chốt triple tối thiểu đầu tiên và ghi vào fixture.

## 3. Môi trường TypeScript/JavaScript tối thiểu (consumer)

| Mục | Chọn tối thiểu | Cơ chế ghim | Trạng thái |
|---|---|---|---|
| Runtime | Node.js LTS (máy dev có node v22.23.4, npm 12.2.1 ngày quan sát) | `engines` trong `package.json` + lockfile (`package-lock.json`) từ S64 | Phiên bản tối thiểu chưa chốt |
| Build | `npm ci` rồi typecheck/build gói domain + SDK đọc IR | script trong `package.json` cấm gọi Python; không build hook ngoài | — |
| Chạy | Node trực tiếp trên IR JSON; kiểm số ngoài miền an toàn của JS là ca âm bắt buộc (xem [oracle](oracle-specification.md)) | — | Không suy hỗ trợ browser |

## 4. Định dạng bàn giao và phép chứng minh môi trường sạch

**Định dạng bàn giao:** (1) tài liệu IR JSON theo lát cắt đã chốt ở [hồ sơ profile](replenishment-slice-profile.md); (2) gói domain đã sinh cho từng ngôn ngữ; (3) corpus/fixture đối chứng đi kèm. Kênh cấp gói (đường dẫn trong repo như `consumer_packages/` hay registry) chốt ở S64–S66; quy ước thư mục đã có tại [source-layout](source-layout.md).

**Phép chứng minh sạch** — áp cùng một phép cho ca thành công và ca lỗi, trên môi trường thỏa cả bốn điều kiện:

1. **Không interpreter:** `python` không có trên `PATH` (gỡ khỏi PATH của tiến trình con đã kiểm), build/run vẫn hoàn tất.
2. **Không checkout tác giả:** thư mục làm việc chỉ chứa gói bàn giao + fixture; không tham chiếu đường dẫn về repo Codology.
3. **Không build hook gọi Python:** không `build.rs`/npm script/lifecycle script nào spawn Python; phẩm chất kiểm bằng liệt kê hook + chạy thử.
4. **Không dịch vụ Python ẩn:** không tiến trình/dịch vụ phụ trợ; mọi đầu vào là file trong gói bàn giao.

Ca thành công: build + đọc IR + kiểm giá trị đúng theo oracle. Ca lỗi: dữ liệu sai đích/sai kind/number ngoài miền an toàn bị từ chối bằng đường dẫn chẩn đoán, không rơi về mặc định.

## 5. Blocker và việc mở ở sprint sau

- **Không có blocker khả dụng toolchain:** cả ba toolchain (Python/uv, Cargo, Node) đều hiện diện trên máy phát triển tại thời điểm chốt.
- **Còn mở, không ghi là đạt:** runner sạch tách biệt với máy dev (CI cô lập) cho S64–S66 chưa được xác lập trong sprint này; MSRV Rust và Node tối thiểu chưa chốt; triple OS đầu tiên chưa chọn. Ba mục này là quyết định bắt buộc trước khi S64–S66 tuyên bố "consumer sạch" — thiếu một mục thì kết quả chỉ được ghi là bằng chứng dev-local.
- Sprint này không đổi toolchain, không cài đặt gì thêm.
