## [2026-11-26] Dùng `codology` làm package Python gốc

**Decision:** Package Python gốc của framework là `codology`.
**Alternatives considered:** `oac`, tên xuất hiện trong cấu trúc package đề xuất trước đó.
**Reason:** Người dùng quyết định thống nhất namespace package với tên dự án Codology; Ontology as Code (OaC) tiếp tục là thuật ngữ khái niệm.
**Consequences:** Các package con dự kiến của Sprint 3 nằm dưới `codology`; cấu trúc chi tiết vẫn được quyết định khi thiết kế triển khai.

## [2026-11-28] Pin psycopg 3.3.9 for isolated PostgreSQL conformance

**Decision:** Pin `psycopg[binary]==3.3.9` in the project's `dev` dependency group and use a local, workspace-contained PostgreSQL 16.9 cluster with separate writer, read-only and observer roles for conformance; the driver is not a runtime dependency of the `codology` package.

**Alternatives considered:** `pgserver` bundles PostgreSQL 16.2 in Apache-2.0 wheels but publishes only CPython 3.9–3.12 wheels, while this project requires Python 3.13; the full EnterpriseDB Windows binary archive has a clear PostgreSQL license but is roughly 300 MB; a second SQLite file is explicitly rejected by the sprint as a non-contrast.

**Reason:** Owner authorized preparing an isolated local PostgreSQL server and psycopg 3. The synchronous psycopg API maps onto the existing synchronous read ports without changing declarations or consumers. The chosen Zonky binary bundle (Apache-2.0 packaging, PostgreSQL binaries, Maven artifact `embedded-postgres-binaries-windows-amd64:16.9.0`) is 22 MB, runs entirely under `.tmp/`, and needs no host-wide service or admin rights. psycopg and psycopg-binary are LGPL-3.0-only and an OSV query for both at 3.3.9 returned no advisories; keeping the pin in `dev` means the shipped library stays dependency-free.

**Consequences:** `pyproject.toml` and `uv.lock` carry a pinned dev driver; conformance reads role-separated endpoints only from host environment variables, never from repo files or artifacts. This enables read/resolve evidence and a reusable fixture config for later tasks, but it does not declare a support matrix, a product runtime dependency, write/ledger/outbox conformance or an invoke case.
