# Tài liệu developer Codology

[← README sản phẩm](../../README.md) · [Đối chiếu mức sẵn sàng](../product-readiness.md) · [Roadmap](../PLAN.md)

Đây là điểm vào cho chi tiết kỹ thuật trước đây nằm trong README. README gốc chỉ giữ phần giới thiệu sản phẩm và đường dẫn; mọi nội dung cài đặt, sử dụng, triển khai, kiểm thử/đối chứng và vận hành nằm ở các trang dưới đây. `codology` là package Python; OaC (Ontology as Code) là tên khái niệm, không phải tên package.

**Đọc theo mức bằng chứng:** *đã kiểm* = có lệnh/fixture/artifact tái lập được trên profile ghi rõ; *chưa kiểm* = có thiết kế hoặc declaration nhưng chưa có bằng chứng chạy tương ứng; *không hỗ trợ* = bị từ chối an toàn tại cửa hoặc nằm ngoài profile. PostgreSQL trong `conformance/` là **đối chứng conformance, không phải adapter sản phẩm hay cam kết support**. Xem [bằng chứng, quyết định và giới hạn](evidence-and-limits.md), [đối chiếu S9/T21](../product-readiness.md#truy-vết-sprint-9-và-quyết-định-hoãn).

## Bắt đầu

- [Quickstart replenishment](replenishment-quickstart.md) — **bắt đầu tại đây** cho một đường trọn từ checkout: cài môi trường (`uv sync`) → seed DB governed-lab → khai báo Python/mapping (declare/bind) → đọc/traverse typed `Product` (`read`) → đề xuất nhập hàng (`decide`) → xem trước không ghi (`preview`) rồi tạo đơn qua đường ghi có guard, đọc lại (`order`/`read-order`) và gửi lại an toàn bằng request key (replay), kèm đường tích hợp composed + relay tới receiver purchasing lab (cấu hình env, đọc pending/delivered/unknown, retry theo từng ranh giới), tuyến extension ở mục 9 (cài/chọn adapter riêng, plugin/hook/strategy, quyền host và tool Python/AI qua catalog do host allowlist; thứ tự preview → invoke → readback → receipt; phân biệt lỗi cấu hình, refusal và pending/unknown), bảng lỗi theo từng bước và giới hạn profile lab.
- [Cài đặt và môi trường](setup.md) — Python/uv, `uv sync`, môi trường tách biệt để tái lập (môi trường tách biệt của quickstart nằm ở mục 1 của guide).
- [Chạy kiểm tra và đối chứng](testing.md) — lệnh ví dụ, pytest, Pyright/Ruff, [check ranh giới import](testing.md#kiểm-tra-ranh-giới-import), conformance và PostgreSQL.
- [Replenishment evidence index A/B/C](../../conformance/evolution/README.md) — pinned baseline, reproducible experiment inputs, per-direction observations, and limits.
- [Pinned Replenishment A/B/C contracts for semantic diff](../../conformance/evolution/fixtures/pinned/README.md) — digest-bound IR/payload pins, provenance and directional read/source evidence.
- [Baseline registry and maintained evolution lane](../../conformance/evolution/REGISTRY.md) — explicit A anchors for every B/C/policy baseline, exit semantics and early-try harness status.
- [Directional compatibility policy](semantic-diff.md#chính-sách-tương-thích-có-chiều-codologyevolutionpolicy) — explicit policy inputs, separate wire/source verdicts, `not_evaluated` fail-closed behavior and CI activation conditions.
- [Cấu trúc nguồn](source-layout.md) — bản đồ thư mục cấp repo, trách nhiệm recovery/effect, cạnh import được/cấm và phần không được check cưỡng chế.

## Hiểu hệ thống
- [Hồ sơ giá trị số, đơn vị và thời gian](numeric-unit-time-profile.md) — hợp đồng portable cho Int64, Decimal/scale, Money, Date, Instant và Duration; có vector biên dùng chung cho ba target.
- [Hồ sơ wire cấu trúc](structural-wire-profile.md) — profile instance độc lập với model/IR versions; chốt presence/nullability, enum, Value lồng, ref/Link, collection và unknown fields với vector dùng chung.

- [Hồ sơ IR hành vi](behavior-ir-profile.md) — hợp đồng `org.codology.behavior/1` trên structural `/2`; Python `export_behavior_ir()` xuất Function, Action, Effect và Approval AST metadata từ Load/Link; Python `read_behavior_ir()`, Rust `BehaviorIrDocument::load_str()` và TypeScript `BehaviorIrDocument.parse()` validate fail-closed, trả catalog/query typed theo exact ref. Reader giữ order có nghĩa, exact references, payload/dedup fields, permission labels và approval tree; scalar type của literal tuân theo giá trị số JSON, không theo token int/float, trong khi bool không bao giờ là số; chỉ đọc metadata, không import declaration hay chạy handler, và permission metadata không thay grant live của host.
- [Khai báo cấu trúc và hành vi](declarations.md) — `ObjectType`/`Value`/`Link`/`Module`, `Action`/`Function` và governance.
- [Hồ sơ IR cấu trúc](structural-ir-profile.md) — hợp đồng `codology.ir.minimal/2` với trục descriptor độc lập `/1` và `/2`; descriptor `/2` ghim metadata numeric/unit/time, presence/nullability, enum, exact reference/key/version và collection. Python exporter/readers, Rust và TypeScript readers fail-closed khi metadata hoặc declaration không biểu diễn được; instance payload vẫn dùng wire version riêng. Cả ba reader dùng chung giới hạn 1024 containers JSON, tính cả root và extension wrappers. Lane IR `/1`, generators và payload lịch sử vẫn riêng.
- [Luồng thực thi và engine](engine.md) — Load/Link/Snapshot, manifest, chờ duyệt, decision, resume, outbox, relay, binding, transaction, đọc có policy, codec/typed object, child action và sổ yêu cầu.
- [Hồ sơ runtime Python/SQLite ứng viên cho Replenishment](runtime-profile-sqlite.md) — biên public runtime ứng viên (read/bind, đề xuất/preview, invoke, kết quả/lỗi, outbox/relay mẫu, lớp host tích hợp), dependency/extra được phép, giới hạn SQLite file-backed, quyết định trước T02–T08 và bằng chứng cài gói ngoài checkout.
- [M2–M3 implementation guide](m2-m3-implementation-guide.md) — sequence, shared Function/Action authorization contract, candidate runner requirements, and evidence limits.

- [Adapter SDK cho tác giả adapter ngoài](adapter-sdk.md) — tuyến từ developer index tới SDK: cài package adapter riêng non-editable (không sửa core, SQLite baseline không cần extra) → host chọn factory tường minh qua `codology.adapter_sdk` với capability đọc hẹp → chạy conformance harness theo capability × profile (phân biệt `verified`/`refused`/`not evaluated`) → đối chiếu ba loại claim declared/conformance/runtime proof; đường bind trực tiếp không registry, không capability ghi.

## Vận hành và bằng chứng

- [Host authority và vận hành](host-operations.md) — authority/local host, login/bootstrap/grant/fixture/recovery, phiên, policy, launcher/RPC và entry point operator.
- [Host cài policy plugin](host-plugins.md) — tuyến của host: cài package tin cậy riêng non-editable → pin selection đúng plugin/version/distribution → đăng ký từ metadata không import candidate chưa chọn → activate tường minh → (nếu là security provider) nối vào cửa `HostPolicyAuthority` hiện hành với verdict live từng lần gọi; bốn trạng thái installed/registered/allowed/active tách bạch, lifecycle hook chỉ qua registry với cleanup công bố, và bảng đọc mọi refusal của registry/provider; execution strategy do host chọn qua cùng registry (inline mặc định, executor tham chiếu với live re-authorize tại nơi thực thi, recovery bằng đúng request key gốc) ở mục 7; plugin là code tin cậy in-process, không phải sandbox.
- [Runbook phục hồi và điều phối an toàn](recovery-runbook.md) — dừng, backup/restore, pending/UNKNOWN, rollback/redrive, quyền và điều kiện pilot trên lab cô lập.
- [Bằng chứng, quyết định và giới hạn](evidence-and-limits.md) — ma trận đã kiểm chứng, quyết định đã chốt, non-claim và đối chiếu T20/T21.
- [Profile, tương thích và quyết định owner](profile-compatibility.md) — bảng public/internal/experimental theo version, môi trường và capability, ví dụ tương thích/không tương thích cùng blocker D1–D7.

## Nâng cấp và rollback

- **Author:** [validate và preflight](author-validation.md) → [build artifact](artifact-build.md) → [semantic diff](semantic-diff.md); theo [Developer Contract](../official/design/developer-contract.md) và [Schema Evolution](../official/design/schema-evolution.md).
- **Host:** [artifact channel](artifact-channel.md) → [resolve revision đã pin](revision-resolution.md) → [migration schema](schema-migration.md)/[representation](representation-migration.md) → [rollout/rollback khi còn pending](rollout-pending.md); theo [Schema Evolution](../official/design/schema-evolution.md) và [quality & compatibility policy](../official/design/quality-compatibility-policy.md).
- **Consumer:** [hợp đồng tương thích consumer](consumer-compatibility.md) và [Consumer Contract](../official/design/consumer-contract.md); pinned revision thắng default, re-query lấy ref mới, không tự downgrade hay retarget ref/cursor.
- **Khung migration Rust:** [khung migration Rust](semantic-diff.md#khung-migration-rust) — `codology.evolution.generate_rust_migration` ghim hợp đồng theo digest, tách file generator khỏi module ánh xạ ứng dụng (sinh lại không ghi đè), và trả lỗi `missing_mapping` thay vì bịa giá trị.
- **Khung migration TypeScript:** [khung migration TypeScript](semantic-diff.md#khung-migration-typescript) — `codology.evolution.generate_ts_migration` ghim hợp đồng theo digest và `bigint` cho số nguyên chính xác, tách file generator khỏi `src/application.ts` (sinh lại không ghi đè), từ chối field lạ ở biên và trả lỗi `missing_mapping` thay vì bịa giá trị.
- **Mẫu mapping B→C:** [mẫu mapping B→C ứng dụng sở hữu](semantic-diff.md#mẫu-mapping-bc-ứng-dụng-sở-hữu) — file ứng dụng Rust/TypeScript cụ thể cho `replenishment.product` (`reorder_target = target_stock`, loại bỏ `safety_stock` có ghi nhận mất mát, ref giữ nguyên) cùng oracle hai implementation và vector âm.
- **Giữ pin qua migration B→C:** [giữ pin qua migration B→C](semantic-diff.md#giữ-pin-qua-migration-bc) — chứng minh đường đọc/migration B→C ở cả Rust và TypeScript giữ nguyên kind/identity/revision/key của ref, từ chối pin mơ hồ và retarget/đổi tên link, và giữ nguyên byte pin yêu cầu đang chờ (runtime tiếp tục yêu cầu chờ là phạm vi S74).

## Tài liệu

- [Định hướng Codology 1.0.0](../next-roadmap/index.md) — hợp đồng mục tiêu cho compiler, engine Python và consumer Rust/TypeScript; không phải hướng dẫn sử dụng bản hiện hành.

- [Kế hoạch triển khai](../PLAN.md)
- [Sprint 4 — lát cắt đồng bộ đã hoàn tất](../sprint-plans/sprint-4.md)
- [Sprint 5 — kế hoạch chờ duyệt và tiếp tục](../sprint-plans/sprint-5.md)
- [Implementation baseline](../official/design/implementation-baseline.md)
- [Developer Contract](../official/design/developer-contract.md)
- [Framework Design v0.1](../official/design/framework-design-v0.1.md)
- [Hướng dẫn author mở rộng](../author-extension-guide.md) — điểm vào cho developer không viết lõi, có CLI link ở §7.
- [CLI consumer độc lập](../../examples/purchase_order_cli/README.md) — lệnh, envelope và non-claims.
- [Author/host/consumer dùng hợp đồng đọc có quản trị](../../examples/governed_read/README.md) — luồng tái lập, discovery/ambiguity/no-path, inspect và limits.
- [Kế hoạch Sprint 9](../sprint-plans/sprint-9.md) — tiêu chí và truy vết, không thay bằng chứng chạy.
