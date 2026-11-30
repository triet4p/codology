# Cài đặt và môi trường

[← Tài liệu developer](README.md) · [README sản phẩm](../../README.md)

Yêu cầu và các bước cài đặt/tái lập từ README trước; mọi lệnh chạy từ gốc repo.

## Yêu cầu

- Python 3.13 (pin trong `.python-version`).
- [uv](https://docs.astral.sh/uv/) để quản lý môi trường và dependency.

## Cài đặt và tái lập

```bash
uv sync
```

Lệnh trên tạo `.venv`, cài package ở chế độ editable và cài nhóm dependency `dev` (pytest, Pyright, Ruff, `argon2-cffi`). Tích hợp host thật cài thêm extra `host` để có verifier Argon2id: `uv sync --extra host` hoặc `uv add "codology[host]"`.

Để tái lập trong môi trường tách biệt mà không thay `.venv` hiện có, đặt `UV_PROJECT_ENVIRONMENT` trước `uv sync` và giữ nó cho mọi `uv run` tiếp theo, ví dụ `UV_PROJECT_ENVIRONMENT=.tmp/verify/venv uv sync`. `.tmp/` đã được git-ignore; đây là cách gói bàn giao được chạy lại độc lập.
