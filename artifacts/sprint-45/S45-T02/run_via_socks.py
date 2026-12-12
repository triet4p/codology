"""Run setup_lab.py through a local SOCKS5 forwarder (IPv6 workaround).

The lab's direct PostgreSQL host is IPv6-only (AAAA, no A record) and this
workstation has no global IPv6 route. WARP in *proxy* mode (local SOCKS5
listener, no system routing/DNS change) can reach it. This orchestrator:

1. reads the owner URL only from env REPL_LAB_PG_URL (never printed),
2. listens on 127.0.0.1:<ephemeral> and forwards each TCP connection through
   the WARP SOCKS5 proxy (default 127.0.0.1:40000, override WARP_SOCKS_PORT)
   to the original direct host:port — the PostgreSQL endpoint is unchanged
   (direct, not the Supabase pooler); TLS is forced with sslmode=require,
3. runs setup_lab.py as a subprocess with the rewritten loopback URL.

Usage:
    REPL_LAB_PG_URL=... python run_via_socks.py [setup_lab.py args...]
Output of the child is inherited unchanged (already secret-redacted).
"""

from __future__ import annotations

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
            try:
                x.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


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
    print(f"forwarder 127.0.0.1:{local_port} -> socks5 127.0.0.1:{proxy_port}"
          " -> direct PG endpoint (host redacted)")

    def accept_loop() -> None:
        while not STOP.is_set():
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=handle, args=(client, ("127.0.0.1", proxy_port),
                                     (target_host, target_port)),
                daemon=True,
            ).start()

    threading.Thread(target=accept_loop, daemon=True).start()
    query = dict(parse_qsl(p.query))
    query["sslmode"] = "require"
    local_url = urlunparse(p._replace(
        netloc=f"{p.username}:{p.password}@127.0.0.1:{local_port}",
        query=urlencode(query),
    ))
    here = os.path.dirname(os.path.abspath(__file__))
    env = dict(os.environ)
    env["REPL_LAB_PG_URL"] = local_url
    try:
        proc = subprocess.run(
            [sys.executable, os.path.join(here, "setup_lab.py"), *sys.argv[1:]],
            env=env,
        )
        return proc.returncode
    finally:
        STOP.set()
        listener.close()


if __name__ == "__main__":
    raise SystemExit(main())
