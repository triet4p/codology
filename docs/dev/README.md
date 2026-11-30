# Tài liệu developer Codology

[← README sản phẩm](../../README.md) · [Đối chiếu mức sẵn sàng](../product-readiness.md) · [Roadmap](../PLAN.md)

Đây là điểm vào cho chi tiết kỹ thuật trước đây nằm trong README. README gốc chỉ giữ phần giới thiệu sản phẩm và đường dẫn; mọi nội dung cài đặt, sử dụng, triển khai, kiểm thử/đối chứng và vận hành nằm ở các trang dưới đây. `codology` là package Python; OaC (Ontology as Code) là tên khái niệm, không phải tên package.

**Đọc theo mức bằng chứng:** *đã kiểm* = có lệnh/fixture/artifact tái lập được trên profile ghi rõ; *chưa kiểm* = có thiết kế hoặc declaration nhưng chưa có bằng chứng chạy tương ứng; *không hỗ trợ* = bị từ chối an toàn tại cửa hoặc nằm ngoài profile. PostgreSQL trong `conformance/` là **đối chứng conformance, không phải adapter sản phẩm hay cam kết support**. Xem [bằng chứng, quyết định và giới hạn](evidence-and-limits.md), [đối chiếu S9/T21](../product-readiness.md#truy-vết-sprint-9-và-quyết-định-hoãn) và [kết quả T20](../../artifacts/sprint-9/workers/S9-T20-A1.md).

## Bắt đầu

- [Cài đặt và môi trường](setup.md) — Python/uv, `uv sync`, môi trường tách biệt để tái lập.
- [Chạy kiểm tra và đối chứng](testing.md) — lệnh chạy ví dụ, pytest, Pyright/Ruff, conformance và biến môi trường PostgreSQL.
- [Ví dụ chạy được](examples.md) — `query → ref → invoke`, consumer nấc 3, CLI, Procurement/Finance, author → consumer, break-glass.

## Hiểu hệ thống

- [Cấu trúc nguồn](source-layout.md) — cây `src/codology/`, ví dụ, conformance và test.
- [Khai báo cấu trúc và hành vi](declarations.md) — `ObjectType`/`Value`/`Link`/`Module`, `Action`/`Function` và governance.
- [Luồng thực thi và engine](engine.md) — Load/Link/Snapshot, manifest, chờ duyệt, decision, resume, outbox, relay, binding, transaction, đọc có policy, codec/typed object, child action và sổ yêu cầu.

## Vận hành và bằng chứng

- [Host authority và vận hành](host-operations.md) — authority/local host, login/bootstrap/grant/fixture/recovery, phiên, policy, launcher/RPC và entry point operator.
- [Bằng chứng, quyết định và giới hạn](evidence-and-limits.md) — ma trận đã kiểm chứng, quyết định đã chốt, non-claim và đối chiếu T20/T21.

## Tài liệu

- [Roadmap](../PLAN.md)
- [Sprint 4 — lát cắt đồng bộ đã hoàn tất](../sprint-plans/sprint-4.md)
- [Sprint 5 — kế hoạch chờ duyệt và tiếp tục](../sprint-plans/sprint-5.md)
- [Implementation baseline](../official/design/implementation-baseline.md)
- [Developer Contract](../official/design/developer-contract.md)
- [Framework Design v0.1](../official/design/framework-design-v0.1.md)
- [Hướng dẫn author mở rộng](../author-extension-guide.md) — điểm vào cho developer không viết lõi, có CLI link ở §7.
- [CLI consumer độc lập](../../examples/purchase_order_cli/README.md) — lệnh, envelope và non-claims.
- [Author/host/consumer dùng hợp đồng đọc có quản trị](../../examples/governed_read/README.md) — luồng tái lập, discovery/ambiguity/no-path, inspect và limits.
- [Bằng chứng bàn giao S6-T5](../../artifacts/sprint-6/tasks/S6-T5-A1.md) — lệnh, kết quả và môi trường tái lập.
- [Kế hoạch Sprint 9](../sprint-plans/sprint-9.md) — tiêu chí và truy vết, không thay bằng chứng chạy.
