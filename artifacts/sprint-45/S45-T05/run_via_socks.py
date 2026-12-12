"""Run the lab PostgreSQL read-bounds test through a local SOCKS5 forwarder.

Same IPv6 workaround as the earlier lab evidence runners: the lab's direct
PostgreSQL host is IPv6-only and this workstation has no global IPv6 route,
so WARP in proxy mode (SOCKS5 on 127.0.0.1:40000) carries the connection.
The PostgreSQL endpoint itself is unchanged (direct, not the Supabase
pooler); TLS is forced with sslmode=require. The owner URL is read only
from env REPL_LAB_PG_URL and never printed.

Usage:
    REPL_LAB_PG_URL=... python run_via_socks.py [pytest args...]
"""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import threading
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

STOP = threading.Event()


def socks_connect(proxy_host: str, proxy_port: int, target_host: str, target_port: int):
    s = socket.create_connection((proxy_host, proxy_port), timeout=15)
    s.sendall(b"\x05\x01\x00")
    resp = s.recv(2)
    if resp != b"\x05\x00":
        raise OSError(f"SOCKS greeting refused: {resp!r}")
    name = target_host.encode()
    req = b"\x05\x01\x00\x03" + bytes([len(name)]) + name + target_port.to_bytes(2, "big")
    s.sendall(req)
    head = s.recv(4)
    if len(head) < 4 or head[1] != 0x00:
        raise OSError(f"SOCKS connect refused: {head!r}")
    atyp = head[3]
    if atyp == 1:
        s.recv(6)
    elif atyp == 3:
        ln = s.recv(1)[0]
        s.recv(ln + 2)
    elif atyp == 4:
        s.recv(18)
    s.settimeout(None)
    return s


def relay(a: socket.socket, b: socket.socket) -> None:
    try:
        while not STOP.is_set():
            try:
                data = a.recv(65536)
            except OSError:
                break
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for x in (a, b):
            with contextlib.suppress(OSError):
                x.shutdown(socket.SHUT_RDWR)


def handle(client: socket.socket, proxy: tuple[str, int], target: tuple[str, int]) -> None:
    try:
        upstream = socks_connect(proxy[0], proxy[1], target[0], target[1])
    except Exception:
        client.close()
        return
    threading.Thread(target=relay, args=(client, upstream), daemon=True).start()
    relay(upstream, client)


def main() -> int:
    owner_url = os.environ.get("REPL_LAB_PG_URL")
    if not owner_url:
        print("FAIL env REPL_LAB_PG_URL is not set")
        return 2
    p = urlparse(owner_url)
    target_host, target_port = p.hostname or "", p.port or 5432
    proxy_port = int(os.environ.get("WARP_SOCKS_PORT", "40000"))

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    listener.settimeout(0.5)
    local_port = listener.getsockname()[1]
    print(
        f"forwarder 127.0.0.1:{local_port} -> socks5 127.0.0.1:{proxy_port}"
        " -> direct PG endpoint (host redacted)"
    )

    def accept_loop() -> None:
        while not STOP.is_set():
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=handle,
                args=(client, ("127.0.0.1", proxy_port), (target_host, target_port)),
                daemon=True,
            ).start()

    threading.Thread(target=accept_loop, daemon=True).start()
    query = dict(parse_qsl(p.query))
    query["sslmode"] = "require"
    local_url = urlunparse(
        p._replace(
            netloc=f"{p.username}:{p.password}@127.0.0.1:{local_port}",
            query=urlencode(query),
        )
    )
    args = sys.argv[1:] or [
        "-m",
        "pytest",
        "tests/test_portable_read_bounds.py::test_postgres_lab_portable_function_read_bounds",
        "-q",
    ]
    env = dict(os.environ)
    env["REPL_LAB_PG_URL"] = local_url
    try:
        proc = subprocess.run([sys.executable, *args], env=env)
        return proc.returncode
    finally:
        STOP.set()
        listener.close()


if __name__ == "__main__":
    raise SystemExit(main())
