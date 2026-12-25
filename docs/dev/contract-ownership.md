# Trách nhiệm giữ hợp đồng và fixture cho lát cắt 1.0.0

[← Tài liệu developer](README.md) · [Bản đồ cấu trúc nguồn](source-layout.md) · [Baseline 0.1.0](compatibility-baseline-0.1.md) · [Kiểm kê cấu trúc công khai](ir-scope-inventory.md) · [Sprint 61](../sprint-plans/sprint-61.md) · [Kế hoạch 1.0.0](../PLAN.md)

Tài liệu này chốt **ai chịu trách nhiệm về từng đầu ra của hợp đồng**, **đặt ở đâu cho bền**, và **đi đường nào để xin quyết định owner** khi sửa hợp đồng, mở rộng phạm vi công bố hoặc đổi chính sách. Đây là bảng phân công theo *vai trò* (không đặt tên cá nhân, không nêu công cụ hay mô hình cụ thể), áp cho lát cắt Replenishment 1.0.0 nêu tại [kế hoạch 1.0.0](../PLAN.md#từ-developer-preview-010-tới-100) và [tiêu chí nghiệm thu](../next-roadmap/conformance-and-release.md).

Nguyên tắc đọc: trang này **không đổi mã, không đổi toolchain, không retire hay chuyển chỗ tài sản hiện có**. Mọi đường dẫn dưới đây hoặc là nơi lưu hiện hành trong cây được track, hoặc là đích lưu bền xác định theo quy ước tại [source-layout §1](source-layout.md#1-thư-mục-cấp-repo) và [§3](source-layout.md#3-đặt-một-thứ-mới-vào-đâu); khi cần thêm thư mục cấp repo mới, phải cập nhật `docs/dev/source-layout.md` trước theo đúng quy tắc của trang đó. Việc gán đầu mối không tự cấp quyền chốt: quyết định thuộc **Owner sản phẩm** theo các đường ở [mục 3](#3-đường-quyết-định-owner-c2).

## 1. Danh mục vai trò chịu trách nhiệm

Mỗi đầu ra ở [mục 2](#2-ma-trận-sở-hữu-đầu-ra-c1) có **đúng một** vai trò chịu trách nhiệm. Vai trò khác có thể là người tiêu thụ, người đối chứng hoặc người kiểm, nhưng không chia sẻ quyền chốt nội dung của đầu ra đó.

| Vai trò | Trách nhiệm chính | Biên không vượt |
| --- | --- | --- |
| `Chủ hợp đồng IR/Wire` | Định dạng IR, version IR, quy tắc wire/value, định danh cấu trúc công khai và ranh giới với `Snapshot`/`Manifest`/`VersionedRef` | Không tự mở rộng tập cấu trúc công khai; không biến chi tiết nội bộ hoặc record in-process thành wire công khai |
| `Chủ SDK Rust` | Hành vi SDK Rust: kiểu sinh, bộ đọc IR động, codec, chẩn đoán và kết quả build/chạy trên môi trường không Python | Không định nghĩa lại IR/wire; không tự công bố mức hỗ trợ nền tảng |
| `Chủ SDK TypeScript` | Hành vi SDK TypeScript: kiểu sinh, bộ đọc IR động, codec, xử lý số ngoài miền an toàn và chẩn đoán | Không định nghĩa lại IR/wire; không tự công bố mức hỗ trợ runtime |
| `Chủ Generator` | Sinh mã Rust/TypeScript, JSON Schema/validator sinh ra và API/CLI generate từ IR đã kiểm; tính tái tạo đầu ra | Không tái sinh mẫu lịch sử đã ghim; không che thay đổi phá vỡ bằng alias ngầm |
| `Chủ Corpus/Fixture` | Nguồn khai báo chuẩn, corpus A/B/C và payload/ca dương–ca âm, fixture đối chứng và gói lịch sử đã pin | Không ghi đè fixture lịch sử; không dùng output Python làm oracle duy nhất |
| `Chủ Profile kiểm` | Tầng kiểm, lane selector, workflow CI, profile môi trường sạch, catalog rule vendor và chính sách kiểm tự động | Không hạ ngưỡng, bỏ ca bắt buộc hoặc đổi count để đạt xanh; không sửa tay record vendor |
| `Chủ chính sách tương thích` | Ma trận public/internal/experimental, các trục version độc lập, baseline đã công bố, quy tắc deprecation và quy ước đặt chỗ | Không tự duyệt thay owner; không sửa retrospectively kết quả sprint trước |

**Owner sản phẩm** là bên chốt quyết định cho ba đường ở [mục 3](#3-đường-quyết-định-owner-c2), ghi nhận bằng văn bản theo thực hành repo (sổ quyết định, gói quyết định owner, mốc kế hoạch và cổng sprint). **Main / worker / reviewer / operator** là vai trò quy trình: Main giữ trạng thái và điều phối, worker triển khai trong phạm vi được giao, reviewer phán quyết bằng chứng độc lập, operator thực hiện checkpoint riêng khi có quyền — theo [quy ước thực hiện S61–S78](../PLAN.md#quy-ước-thực-hiện-s61s78). Không vai trò quy trình nào thay thế Owner sản phẩm trong các quyết định nội dung.

## 2. Ma trận sở hữu đầu ra (C1)

| Đầu ra | Nơi lưu bền theo quy ước repo | Đầu mối chịu trách nhiệm | Ranh giới và căn cứ |
| --- | --- | --- | --- |
| **IR + wire contract** (đặc tả cấu trúc/format IR, version IR, quy tắc wire/value, JSON Schema và validator độc lập) | Đích thiết kế 1.0 tại `docs/next-roadmap/semantic-model-and-ir.md`, `docs/next-roadmap/types-and-validation.md`; khi chốt thành chuẩn lâu dài nằm ở `docs/official/`; hợp đồng kỹ thuật đang duy trì và đối chiếu trong `docs/dev/` (`ir-scope-inventory.md`, `profile-compatibility.md`, `compatibility-baseline-0.1.md`, trang này); định danh/module pin hiện hành thuộc `src/codology/model/` và `src/codology/read/` theo [source-layout §2](source-layout.md#2-srccodology-theo-module-sở-hữu) | `Chủ hợp đồng IR/Wire` | IR là trục version riêng, **không** suy từ `Snapshot`, `PinnedManifest` (`codology.manifest/1`), `PinnedReadManifest` (`codology.manifest/2`), `VersionedRef` in-process hay `__all__`/wheel ([baseline §2, §4](compatibility-baseline-0.1.md#2-tách-các-trục-version-c2)); ranh giới JSON Schema vs standalone validator theo [conformance-and-release §3](../next-roadmap/conformance-and-release.md#3-dữ-liệu-và-kết-quả-chuẩn) |
| **Rust SDK** (gói domain đã sinh, bộ đọc IR, codec Rust, consumer tối thiểu) | Distribution tiêu thụ độc lập trong `consumer_packages/<package>/` với manifest của ngôn ngữ tương ứng (cùng nhóm với các distribution riêng hiện có tại [source-layout §1](source-layout.md#1-thư-mục-cấp-repo), mục `consumer_packages/<package>/`); tài liệu sử dụng/kiểm tại `docs/dev/`; ca đối chứng tại `tests/` và `conformance/` | `Chủ SDK Rust` | Không nằm trong wheel core (`src/codology/`); bắt buộc chứng minh build/chạy, introspection và codec thật không có Python ([native-consumption §1](../next-roadmap/native-consumption.md#1-ai-cần-cài-gì), [conformance-and-release §4.2](../next-roadmap/conformance-and-release.md#42-dùng-kiểu-tĩnh-và-đọc-metadata-động)); khi tạo thư mục/package mới phải cập nhật `source-layout.md` trước |
| **TypeScript SDK** (gói domain đã sinh, bộ đọc IR, codec TypeScript, consumer tối thiểu) | Distribution tiêu thụ độc lập trong `consumer_packages/<package>/` với manifest của ngôn ngữ tương ứng; tài liệu tại `docs/dev/`; ca đối chứng tại `tests/` và `conformance/` | `Chủ SDK TypeScript` | Phải bảo toàn số ngoài miền an toàn của `number`, phân biệt missing/null và không dùng `as` ép kiểu thay decode ([native-consumption §2.2](../next-roadmap/native-consumption.md#22-dùng-codec-và-validator-bản-địa)); không tự suy hỗ trợ mọi browser/OS |
| **Generator** (sinh mã Rust/TypeScript, sinh JSON Schema/validator, API/CLI generate) | Tooling tác giả trong `src/codology/author/` theo [source-layout §2](source-layout.md#2-srccodology-theo-module-sở-hữu) (cùng module với inspection/diff/testkit); lệnh tái lập tại `docs/dev/`; regression tại `tests/`, đầu ra đối chứng tại `conformance/` | `Chủ Generator` | Generator tiêu thụ IR đã kiểm, không đọc backend; đầu ra phải tái tạo được từ đầu vào đã ghim ([conformance-and-release §4.1](../next-roadmap/conformance-and-release.md#41-tạo-đầu-ra-từ-nguồn-chuẩn)); không tái sinh gói A lịch sử ([§4.4](../next-roadmap/conformance-and-release.md#44-thay-đổi-mô-hình-trên-cùng-consumer)) |
| **Corpus / fixtures** (nguồn khai báo Replenishment, corpus A/B/C, payload hợp lệ/lỗi, fixture đối chứng hai tenant và gói lịch sử đã pin) | Nguồn chuẩn trong `examples/replenishment/`; fixture/corpus và ma trận giá trị trong `conformance/` (`canonical.py`, `fixtures.py`, `field_fixture.py`, `value_matrix.py`, `queue_read_*`); fixture regression trong `tests/` (`conftest.py`, `test_host_fixture.py`, `test_object_set_fixture.py`, `tests/typing/`, `tests/diff_domains/`); mô tả nguồn/ghim tại `docs/dev/` và [conformance-and-release §3](../next-roadmap/conformance-and-release.md#3-dữ-liệu-và-kết-quả-chuẩn) | `Chủ Corpus/Fixture` | Mỗi ca ghi rõ phiên bản mô hình/wire, payload, kỳ vọng độc lập và lớp chịu trách nhiệm; giữ mẫu A và consumer A gốc, không ghi đè ([conformance-and-release §3, §4.4](../next-roadmap/conformance-and-release.md#3-dữ-liệu-và-kết-quả-chuẩn)); không lưu corpus bền trong `artifacts/` cục bộ |
| **Check profiles** (tầng kiểm, lane selector, profile môi trường sạch, CI workflow, policy kiểm tự động) | `tests/run_tiers.py` + `tests/test_tiers.json` (selector versioned duy nhất), `docs/dev/testing.md`, `.github/workflows/regression.yml` và `.github/workflows/proof.yml`, runner `conformance/__main__.py`/`runner.py`/`backends.py`/`topology.py`, `.swe/policy.toml`, `rules/*.toml` + `aw-swe.lock` | `Chủ Profile kiểm` | Lane bắt buộc fail-closed, proof lane opt-in ([testing.md#workflow-regression-github-actions](testing.md#workflow-regression-github-actions)); `rules/` và `aw-swe.lock` chỉ cập nhật bằng re-vendor ([AGENTS.md](../../AGENTS.md), [source-layout §1](source-layout.md#1-thư-mục-cấp-repo)); tách môi trường tạo gói có Python khỏi môi trường consumer sạch |
| **Chính sách tương thích** (trục version độc lập, bề mặt public/internal/experimental, baseline đã công bố, deprecation, quy ước đặt chỗ) | `docs/dev/profile-compatibility.md`, `docs/dev/consumer-compatibility.md`, `docs/dev/compatibility-baseline-0.1.md`, `docs/dev/source-layout.md`, `docs/official/design/quality-compatibility-policy.md`, `docs/next-roadmap/evolution-and-migration.md`, sổ quyết định `.agents/memory/decisions.md` | `Chủ chính sách tương thích` | Một trục xanh không kéo trục khác ([baseline §2](compatibility-baseline-0.1.md#2-tách-các-trục-version-c2)); D1–D7 và blocker tại [profile-compatibility §4](profile-compatibility.md#4-d1d7-owner-đã-xác-lập-hoặc-blocker-và-mốc-xem-lại) vẫn giữ nguyên; `0.1.0` không có cam kết API-stability/parity/SLA |

Ghi chú về SDK và package mới: `consumer_packages/` theo [source-layout §1](source-layout.md#1-thư-mục-cấp-repo) hiện mô tả distribution Python cài độc lập (`host_tool_consumer`). Khi đưa SDK Rust/TypeScript vào nhóm này, mỗi SDK là một distribution riêng với manifest bản địa của nó (`Cargo.toml`, `package.json`), không gộp vào wheel core, và **cập nhật `docs/dev/source-layout.md` trước** để bản đồ thư mục vẫn là nguồn duy nhất. Đây là một phần của đường mở rộng phạm vi công bố ở [mục 3.2](#32-mở-rộng-phạm-vi-công-bố-published-scope-widening).

## 3. Đường quyết định owner (C2)

Ba đường dưới đây **riêng biệt và không ủy quyền chéo**: quyết định sửa hợp đồng không tự mở rộng phạm vi công bố; quyết định mở rộng phạm vi không tự đổi chính sách tương thích; quyết định đổi chính sách không tự sửa hợp đồng hay nâng mức công bố. Một quyết định ở mốc A không tự duyệt mốc B hoặc C ([PLAN.md](../PLAN.md#từ-developer-preview-010-tới-100)). Mọi thay đổi nội dung đều đi qua Owner sản phẩm; worker không tự phê duyệt.

### 3.1 Sửa hợp đồng (contract edit)

Áp dụng khi đổi định dạng/version IR, quy tắc wire/value, chữ ký hoặc hành vi codec của SDK, giao diện generator, hoặc sửa ca kỳ vọng của hợp đồng đã chốt (kể cả sửa baseline 0.1.0).

1. Vai trò sở hữu tương ứng ([mục 2](#2-ma-trận-sở-hữu-đầu-ra-c1)) lập đề xuất nêu rõ `cũ → mới`, lý do, trục version bị tác động, ca hồi quy bị ảnh hưởng và tài liệu/fixture cần cập nhật; để ở trang hợp đồng `docs/dev/` tương ứng (IR/wire → `Chủ hợp đồng IR/Wire`, SDK → chủ SDK tương ứng, generator → `Chủ Generator`).
2. Đề xuất trình Owner sản phẩm theo đường **quyết định owner ghi trong sổ quyết định** [`.agents/memory/decisions.md`](../../.agents/memory/decisions.md) (mục `**Decision:** ... **Alternatives considered:** ... **Reason:** ... **Consequences:**`), đồng thời cập nhật ô tương ứng trong [track-entry-decisions §3.0](../official/design/track-entry-decisions.md#30-quyết-định-owner-đã-duyệt-phản-hồi-gửi-main) hoặc [profile-compatibility §4](profile-compatibility.md#4-d1d7-owner-đã-xác-lập-hoặc-blocker-và-mốc-xem-lại) nếu quyết định mở/đóng blocker D1–D7. Nếu nội dung là chuẩn thiết kế lâu dài thì đặt tại `docs/official/` theo [source-layout §1](source-layout.md#1-thư-mục-cấp-repo).
3. Cổng thực thi: hợp đồng trọng yếu và tương tác giữa thành phần đi **Full** theo [PLAN.md §Quy ước thực hiện S61–S78](../PLAN.md#quy-ước-thực-hiện-s61s78) — ứng viên đóng băng, reviewer độc lập PASS trên đúng ứng viên, sau đó operator khác thực hiện checkpoint riêng khi có quyền; task tài liệu/hành vi đơn lẻ đi **Light** nhưng vẫn không tự cấp quyền chốt. Không đổi retrospectively baseline đã công bố hay kết quả sprint trước ([track-entry-decisions §1](../official/design/track-entry-decisions.md#1-nguyên-tắc-đọc)).

### 3.2 Mở rộng phạm vi công bố (published-scope widening)

Áp dụng khi thêm cấu trúc công khai ngoài lát cắt `Product`, thêm ngôn ngữ/SDK, thêm backend/profile được công bố, chuyển `experimental` → `public`, đổi kênh phân phối, hoặc thêm thư mục cấp repo mới.

1. Đề xuất nêu tập export/facts mới, phạm vi chưa hỗ trợ và **bằng chứng tối thiểu** theo ma trận [conformance-and-release §5](../next-roadmap/conformance-and-release.md#5-ma-trận-quyết-định-cho-bản-10); đặt tại `docs/next-roadmap/` và gắn vào mốc A/B/C tương ứng trong [PLAN.md](../PLAN.md#từ-developer-preview-010-tới-100) cùng cổng sprint trong [sprint plan](../sprint-plans/sprint-61.md#quyết-định-rủi-ro-và-điều-kiện-qua-sprint).
2. Quyết định owner ghi dạng `OD-*`, `Txx-Dx` hoặc mục `**Decision:**` tại [`.agents/memory/decisions.md`](../../.agents/memory/decisions.md), [track-entry-decisions §3.1–3.4](../official/design/track-entry-decisions.md#3-gói-quyết-định-cần-owner) hoặc [profile-compatibility §4 D1–D7](profile-compatibility.md#4-d1d7-owner-đã-xác-lập-hoặc-blocker-và-mốc-xem-lại); **không** tự coi một lát cắt chạy được là cam kết support ([conformance-and-release §6](../next-roadmap/conformance-and-release.md#6-cách-đọc-kết-quả-và-phần-còn-mở)).
3. Nếu mở rộng làm thay đổi cây thư mục cấp repo, `Chủ chính sách tương thích` cập nhật `docs/dev/source-layout.md` **trước** khi tạo thư mục ([source-layout §1, §3](source-layout.md#3-đặt-một-thứ-mới-vào-đâu)). Không mở rộng từ `0.1.0` sang 1.0 bằng cách suy từ wheel, `__all__` hay kết quả conformance ([baseline §1.3, §4](compatibility-baseline-0.1.md#4-không-được-suy-thành-hợp-đồng-wire-công-khai-c4)).

### 3.3 Thay đổi chính sách (policy change)

Áp dụng khi đổi ma trận public/internal/experimental, quy tắc deprecation, chính sách theo chiều tương thích, ngưỡng/lane CI, `.swe/policy.toml` hoặc catalog rule đã vendor.

1. `Chủ chính sách tương thích` (chính sách nội dung/phát hành) hoặc `Chủ Profile kiểm` (lane, CI, `.swe/policy.toml`, `rules/`) lập đề xuất ghi rõ `cũ → mới`, lý do, phạm vi áp dụng và điều kiện đo nếu có ngưỡng định lượng.
2. Quyết định owner ghi tại [`.agents/memory/decisions.md`](../../.agents/memory/decisions.md) kèm `old → new` và lý do ([track-entry-decisions §1](../official/design/track-entry-decisions.md#1-nguyên-tắc-đọc)), rồi cập nhật [profile-compatibility §4](profile-compatibility.md#4-d1d7-owner-đã-xác-lập-hoặc-blocker-và-mốc-xem-lại) / [quality-compatibility-policy §8](../official/design/quality-compatibility-policy.md#8-quyết-định-owner-cần-chốt) hoặc `.swe/policy.toml`; nếu đổi tiêu chí đã duyệt thì ghi yêu cầu cũ → mới tại cổng sprint/PLAN, **không sửa retrospectively** kết quả cũ và không hạ tiêu chí để đạt PASS ([PLAN.md §Quy ước thực hiện S61–S78](../PLAN.md#quy-ước-thực-hiện-s61s78), [testing.md](testing.md#workflow-regression-github-actions)).
3. Record trong `rules/*.toml` và `aw-swe.lock` chỉ đổi bằng re-vendor từ binary; tuyệt đối không sửa tay ([AGENTS.md](../../AGENTS.md), [source-layout §1](source-layout.md#1-thư-mục-cấp-repo)).

| Đường | Vai trò đề xuất | Nơi ghi quyết định owner | Cổng / tài liệu cập nhật | Không được tự làm |
| --- | --- | --- | --- | --- |
| Sửa hợp đồng | `Chủ hợp đồng IR/Wire` / chủ SDK / `Chủ Generator` | `.agents/memory/decisions.md`; `track-entry-decisions §3.0`; `profile-compatibility §4` | Full review + checkpoint riêng khi trọng yếu; `docs/dev/`, `docs/official/` | Đổi version, wire hoặc baseline đã chốt; dùng output Python làm oracle |
| Mở rộng phạm vi công bố | `Chủ hợp đồng IR/Wire` cùng chủ đầu ra bị mở rộng | `.agents/memory/decisions.md` (`OD-*`, `Txx-Dx`); `track-entry-decisions §3.x`; `D1–D7` | Mốc A/B/C của `docs/PLAN.md`; cổng sprint; `source-layout.md` trước khi thêm thư mục | Coi lát cắt A là cam kết 1.0/support; tái sinh gói lịch sử |
| Thay chính sách | `Chủ chính sách tương thích` / `Chủ Profile kiểm` | `.agents/memory/decisions.md` (`old → new` + lý do) | `profile-compatibility §4`, `quality-compatibility-policy §8`, `.swe/policy.toml`, lane/CI | Hạ ngưỡng, bỏ ca bắt buộc, sửa tay record vendor, đổi retroactively kết quả cũ |

## 4. Bằng chứng bền và hồ sơ cục bộ `artifacts/` (C3)

Quy tắc gốc nằm ở [source-layout §1 mục "Thư mục cục bộ"](source-layout.md#thư-mục-cục-bộ-không-phải-nhà-của-mã-nguồn) và [§3](source-layout.md#3-đặt-một-thứ-mới-vào-đâu): *"Bằng chứng/hồ sơ của một lượt làm việc → `artifacts/` cục bộ; muốn nó sống bền thì viết thành lệnh/tài liệu tái lập được ở `docs/dev/` hoặc test ở `tests/`"*. [AGENTS.md](../../AGENTS.md), [PLAN.md](../PLAN.md#tổng-quan) và [profile-compatibility.md](profile-compatibility.md) nhắc lại: repo-root `artifacts/` bị `.gitignore` giữ ngoài lịch sử; liên kết vào đây chỉ vị trí hồ sơ cục bộ, có thể không phân giải được trong bản clone mới và **không phải bằng chứng truy cập được công khai**; không re-track (`git ls-files artifacts/` rỗng tại baseline).

| Loại | Vị trí | Cách dùng trong hồ sơ hợp đồng |
| --- | --- | --- |
| **Bằng chứng bền** (tracked, có thể review lại trên clone sạch) | `docs/dev/`, `docs/official/`, `docs/next-roadmap/`, `docs/PLAN.md`, `docs/sprint-plans/`, `.agents/memory/decisions.md`, `src/codology/`, `tests/`, `conformance/`, `examples/`, `consumer_packages/`, `adapter_packages/`, `.github/workflows/`, `.swe/policy.toml`, `rules/` + `aw-swe.lock` | Đặc tả, lệnh tái lập, oracle độc lập, test/conformance và quyết định owner được dẫn link trực tiếp; kết quả phải phân biệt *đã đạt / không đạt / chưa kiểm được / ngoài phạm vi công bố* ([conformance-and-release §6](../next-roadmap/conformance-and-release.md#6-cách-đọc-kết-quả-và-phần-còn-mở)) |
| **Hồ sơ cục bộ** (gitignored, chỉ trên máy làm việc) | `artifacts/` ở gốc repo (state, worker evidence, review, checkpoint theo sprint), `experiments/`, `.tmp/`, `.venv/`, `dist/`, `build/`, cache | Dùng để làm việc và bàn giao nội bộ; **không** dẫn làm bằng chứng duy nhất trong tài liệu bền, không lưu corpus/spec/SDK tại đây, không `git add -f` |
| **Dễ nhầm** | `src/codology/artifacts/` | Là *module thư viện* build/verify/channel/revision resolution đóng vào wheel ([source-layout §2](source-layout.md#2-srccodology-theo-module-sở-hữu)), **không** phải thư mục hồ sơ cục bộ ở gốc repo |

Hệ quả cho sáu đầu ra ở [mục 2](#2-ma-trận-sở-hữu-đầu-ra-c1): kết quả kiểm của Rust/TypeScript, bảng oracle và kết quả A/B/C chỉ được tính là bằng chứng bền khi được ghi lại bằng lệnh tái lập + fixture/tracked test tại `docs/dev/`, `tests/` hoặc `conformance/`; bản ghi chạy thô trong `artifacts/` là phụ trợ cục bộ.

## 5. Kiểm kê tài sản hiện có và đầu mối giữ (C4)

Phân công dưới đây **chỉ gán trách nhiệm**, không di chuyển, đổi tên hay retire bất kỳ file/thư mục nào.

### 5.1 `conformance/`

| Tài sản hiện có | Vai trò giữ | Ghi chú biên |
| --- | --- | --- |
| `conformance/__init__.py`, `canonical.py`, `fixtures.py`, `field_fixture.py`, `fieldmap.py`, `value_matrix.py`, `queue_read_cases.py`, `queue_read_routes.py`, `queue_read_matrix.py`, `queue_read_evidence.py`, `queue_read_support.py`, `links.py`, `link_routes.py`, `guarded_writes.py`, `commit_fault.py`, `secure_read.py` | `Chủ Corpus/Fixture` | Fixture hai tenant, ánh xạ field, observer đọc độc lập và ma trận giá trị/backend; không phải cam kết hỗ trợ sản phẩm ([source-layout §1](source-layout.md#1-thư-mục-cấp-repo)) |
| `conformance/__main__.py`, `runner.py`, `backends.py`, `topology.py`, `observer.py`, `governed_read_postgres.py`, `postgres.py`, `postgres_approval.py`, `postgres_approval_ports.py`, `postgres_break_glass.py`, `postgres_host.py`, `postgres_link_routes.py`, `postgres_links.py`, `postgres_outbox.py`, `postgres_typed.py`, `postgres_unit.py`, `postgres_value_matrix.py` | `Chủ Profile kiểm` | Cách chạy harness (`uv run python -m conformance`: `0` đạt / `2` thiếu điều kiện / `1` fail) và topology/profile đối chứng; harness PostgreSQL **giữ nguyên là đối chứng**, không retire và không suy thành support |

### 5.2 Fixture và selector trong `tests/`

| Tài sản hiện có | Vai trò giữ |
| --- | --- |
| `tests/conftest.py`, `tests/test_host_fixture.py`, `tests/test_object_set_fixture.py`, `tests/diff_domains/`, `tests/typing/` (kiểm `assert_type` và lỗi kiểu có chủ đích), module hỗ trợ `*_inputs.py` / `*_support.py` / `*_runner.py` | `Chủ Corpus/Fixture` |
| `tests/run_tiers.py`, `tests/test_tiers.json` (`codology.test-tiers/v1`), `tests/run_durable_process.py` và các `tests/test_*.py` là ca hồi quy/cổng | `Chủ Profile kiểm` (fixture do `Chủ Corpus/Fixture` cung cấp khi ca dùng dữ liệu chuẩn) |

Selector là nguồn duy nhất cho lane versioned; đổi số thu thập phải đi cùng thay đổi vector trong cùng thay đổi ([testing.md#tầng-kiểm-tra-một-selector-versioned-duy-nhất](testing.md#tầng-kiểm-tra-một-selector-versioned-duy-nhất), `tests/test_tiers.json`).

### 5.3 `examples/`

| Tài sản hiện có | Vai trò giữ |
| --- | --- |
| `examples/replenishment/model.py`, `decision.py`, `runtime.py`, `action.py` và các file kèm theo | `Chủ Corpus/Fixture` — nguồn khai báo chuẩn cho lát cắt 1.0 ([conformance-and-release §2](../next-roadmap/conformance-and-release.md#2-mốc-đối-chiếu-trong-repository)) |
| Các kịch bản học/chạy khác (`procurement_finance`, `break_glass_access`, `atomic_approval`, `conditional_approval`, `purchase_order_cli`, `governed_read`, `domain_read`, `inbox_contract`, `library_queue_traversal`) và module lab/hỗ trợ (`logical_projection`, `evolution_binding`, `evolution_candidate`, `evolution_pending`) | `Chủ Corpus/Fixture` — giữ nguyên theo vai trò trong [source-layout §1](source-layout.md#1-thư-mục-cấp-repo); không đưa vào wheel core |

### 5.4 `docs/dev/*`

| Nhóm trang trong `docs/dev/` | Vai trò giữ |
| --- | --- |
| `ir-scope-inventory.md`, `declarations.md`, `semantic-diff.md`, `author-validation.md`, `author-test-kit.md` | `Chủ hợp đồng IR/Wire` (đối chiếu cấu trúc/dữ kiện Load/Link và ngữ nghĩa diff) |
| `profile-compatibility.md`, `consumer-compatibility.md`, `compatibility-baseline-0.1.md`, `source-layout.md`, `evidence-and-limits.md`, `rollout-pending.md` | `Chủ chính sách tương thích` (ma trận/profile, baseline, quy ước đặt chỗ và giới hạn bằng chứng) |
| `testing.md`, `setup.md`, `clean-install.md`, `examples.md` | `Chủ Profile kiểm` (lệnh kiểm, môi trường cài sạch, cách chạy kịch bản) |
| `adapter-sdk.md`, `postgres-product-adapter.md`, `host-operations.md`, `host-plugins.md`, `recovery-runbook.md`, `schema-migration.md`, `representation-migration.md`, `revision-resolution.md`, `artifact-build.md`, `artifact-channel.md`, `m2-m3-implementation-guide.md`, `replenishment-quickstart.md`, `engine.md` | `Chủ chính sách tương thích` giữ chung quy ước vận hành/biên cam kết theo [source-layout §1](source-layout.md#1-thư-mục-cấp-repo); nội dung chi tiết thuộc module sở hữu tương ứng tại [source-layout §2](source-layout.md#2-srccodology-theo-module-sở-hữu) (`host/`, `adapters/`, `actions/`, `artifacts/`) |
| `README.md`, `contract-ownership.md` (trang này) | `Chủ chính sách tương thích` giữ điểm vào và bản đồ phân công; `Chủ hợp đồng IR/Wire` đồng đối chiếu nội dung hợp đồng trên `contract-ownership.md` |

### 5.5 Catalog rule, policy và sổ quyết định

| Tài sản hiện có | Vai trò giữ |
| --- | --- |
| `rules/CFG-002.toml`, `DEP-001.toml`, `DEP-002.toml`, `DOC-005.toml`, `SUP-001.toml`, `SUP-003.toml`, `TST-006.toml` và `aw-swe.lock` | `Chủ Profile kiểm` — vendor từ binary, **không sửa tay** ([AGENTS.md](../../AGENTS.md)) |
| `.swe/policy.toml` (hiện không khai báo subsection) và `.swe/scope/` khi có manifest được duyệt | `Chủ Profile kiểm` — thay đổi đi qua [mục 3.3](#33-thay-đổi-chính-sách-policy-change) |
| `.agents/memory/decisions.md`, `docs/official/design/track-entry-decisions.md`, `docs/official/design/quality-compatibility-policy.md` | `Chủ chính sách tương thích` — nơi lưu quyết định owner, không phải nơi worker tự ghi phê duyệt |

### 5.6 Giữ nguyên lịch sử

Không có tài sản nào bị retire, đổi tên hay dời chỗ trong đợt này: `conformance/` vẫn là harness đối chứng (không phải product support claim), `tests/` và `examples/` giữ nguyên vai trò, `rules/` vendor và `aw-swe.lock` không đổi, đường import canonical không thêm alias, baseline `v0.1.0` và các blocker `D1–D7` tại [profile-compatibility §4](profile-compatibility.md#4-d1d7-owner-đã-xác-lập-hoặc-blocker-và-mốc-xem-lại) không bị sửa, và các liên kết lịch sử tới `artifacts/` vẫn chỉ hồ sơ cục bộ ([PLAN.md](../PLAN.md#tổng-quan)).

## 6. Giới hạn và liên kết

- Trang này **không** phê duyệt lát cắt, không chọn profile tối thiểu, không chọn toolchain/OS, không công bố API ổn định hay support matrix; những nội dung đó vẫn là quyết định owner riêng tại [Sprint 61](../sprint-plans/sprint-61.md#quyết-định-rủi-ro-và-điều-kiện-qua-sprint), [PLAN.md](../PLAN.md#từ-developer-preview-010-tới-100) và [conformance-and-release §6](../next-roadmap/conformance-and-release.md#6-cách-đọc-kết-quả-và-phần-còn-mở).
- Đường dẫn tới `consumer_packages/<package>/` cho SDK Rust/TypeScript là đích lưu bền theo quy ước [source-layout §1](source-layout.md#1-thư-mục-cấp-repo), không phải thư mục đã tồn tại tại baseline này.
- Liên kết tham khảo: [source-layout](source-layout.md) · [ir-scope-inventory](ir-scope-inventory.md) · [compatibility-baseline-0.1](compatibility-baseline-0.1.md) · [profile-compatibility](profile-compatibility.md) · [testing](testing.md) · [native-consumption](../next-roadmap/native-consumption.md) · [conformance-and-release](../next-roadmap/conformance-and-release.md) · [PLAN](../PLAN.md) · [Sprint 61](../sprint-plans/sprint-61.md) · [AGENTS.md](../../AGENTS.md).
