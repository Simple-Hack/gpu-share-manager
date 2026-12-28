"""OpenSSH ProxyCommand helper for built-in rootless EasyTier links (Windows & Linux).

Usage (written automatically into ~/.ssh/config by gpu-share-manager):
  ProxyCommand "<python>" "<app>/easytier_proxy.py" "<alias>"

Starts or reuses the per-alias detached easytier-core --no-tun tunnel,
completes the 0-RTT authenticated device-lock handshake (GPE1), and splices
stdin/stdout to the host SSH stream with 64 KiB chunks.
"""
import os
from pathlib import Path
import socket
import struct
import sys
import threading
import time

APP_DIR = str(Path(__file__).resolve().parent)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import easytier_engine


def _set_binary_stdio():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(0, os.O_BINARY)
        msvcrt.setmode(1, os.O_BINARY)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("对端在设备校验阶段关闭了连接（请确认机主授权仍在生效）。")
        buf.extend(chunk)
    return bytes(buf)


def _connect_and_handshake(alias: str, local_port: int, room_secret: str, timeout: float = 24.0) -> socket.socket:
    dev_id = easytier_engine.get_or_create_device_id()
    dev_name = easytier_engine.local_device_name()
    started = time.monotonic()
    deadline = started + timeout
    restarted = False
    cur_port = int(local_port)
    last_err = None
    while time.monotonic() < deadline:
        sock = None
        try:
            sock = socket.create_connection(("127.0.0.1", cur_port), timeout=3.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(6.0)
            sock.sendall(easytier_engine.pack_handshake(room_secret, dev_id, dev_name))
            status = _recv_exact(sock, 1)
            if status == b"\x00":
                sock.settimeout(None)
                return sock
            if status == b"\x01":
                elen = struct.unpack(">H", _recv_exact(sock, 2))[0]
                if elen > 1024:
                    raise RuntimeError("主机返回了异常的错误信息长度")
                msg = _recv_exact(sock, elen).decode("utf-8", errors="replace")
                sock.close()
                raise PermissionError(msg)
            sock.close()
            raise RuntimeError("主机返回了未知握手状态")
        except PermissionError:
            raise
        except Exception as exc:
            last_err = exc
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            # Auto-heal a dead or disconnected client tunnel (e.g. after laptop sleep/wake or Wi-Fi switch)
            if not restarted and (time.monotonic() - started) >= 8.0 and (deadline - time.monotonic()) >= 6.0:
                restarted = True
                try:
                    cst = easytier_engine.client_tunnel_status(alias)
                    if (not cst.get("running")) or int(cst.get("relays_up") or 0) == 0:
                        nst = easytier_engine.ensure_client_tunnel(alias, wait_ready=8.0, force_restart=True)
                        cur_port = int(nst["local_port"])
                        continue
                except Exception:
                    pass
            if time.monotonic() >= deadline:
                break
            time.sleep(0.6)
    raise RuntimeError(f"无法通过 EasyTier 连接到机主主机（请确认机主在线且授权生效）：{last_err}")


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write("Usage: easytier_proxy.py <alias>\n")
        return 2
    _set_binary_stdio()
    try:
        alias = easytier_engine.validate_alias(args[0])
        cfg = easytier_engine.load_client_et_config(alias)
        if not cfg:
            raise RuntimeError(f"找不到连接「{alias}」的 EasyTier 配置，请重新导入连接码。")
        if cfg.get("data_dir"):
            os.environ.setdefault("GPU_MANAGER_DATA_DIR", str(cfg["data_dir"]))
        st = easytier_engine.ensure_client_tunnel(alias, wait_ready=14.0)
        sock = _connect_and_handshake(alias, int(st["local_port"]), str(cfg["room_secret"]), timeout=24.0)
    except Exception as exc:
        sys.stderr.write(f"[GPU Share EasyTier] {exc}\n")
        sys.stderr.flush()
        return 2

    done = threading.Event()

    def _stdin_to_sock():
        try:
            while not done.is_set():
                data = os.read(0, 65536)
                if not data:
                    break
                sock.sendall(data)
        except OSError:
            done.set()
        finally:
            # Half-close write side only so remaining stdout from the SSH server still drains cleanly.
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _sock_to_stdout():
        try:
            while not done.is_set():
                data = sock.recv(65536)
                if not data:
                    break
                view = memoryview(data)
                written = 0
                while written < len(data):
                    n = os.write(1, view[written:])
                    if n <= 0:
                        return
                    written += n
        except OSError:
            pass
        finally:
            done.set()

    t1 = threading.Thread(target=_stdin_to_sock, daemon=True)
    t2 = threading.Thread(target=_sock_to_stdout, daemon=True)
    t1.start()
    t2.start()
    while not done.is_set():
        done.wait(0.2)
    try:
        sock.close()
    except OSError:
        pass
    t2.join(timeout=0.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
