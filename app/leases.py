"""Desktop controller for the GPU gateways using encrypted one-shot connection codes."""
import asyncio
import base64
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess as sp
import tempfile
import threading
import time

from client_profile import prepare, validate_profile, windows_protect
import easytier_engine
import hosts_store
import link_codec
import platform_compat
from request_info import (
    CONTROLLER, check_tailscale_peer, is_generic_peer_host,
    maybe_remember_device_alias, resolve_peer_label, tailnet_endpoint, validate_lan_pair,
)

CLOSED = {"已撤销", "已到期", "已停止"}
UNIT = re.compile(r"gpu-lease-[a-f0-9]{16}")
PROBE = Path(__file__).with_name("file_probe.py")
spec = importlib.util.spec_from_file_location("gateway", CONTROLLER)
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)


def make_ephemeral_key():
    """Generate a per-grant Ed25519 keypair in temp dir and return (public_key, fingerprint, private_key)."""
    keygen_bin = platform_compat.find_exe("ssh-keygen", "ssh-keygen")
    with tempfile.TemporaryDirectory(dir=hosts_store.tmp_dir()) as d:
        k = Path(d) / "grant_key"
        sp.run(
            [keygen_bin, "-q", "-t", "ed25519", "-N", "", "-C", "gpu-link", "-f", str(k)],
            stdin=sp.DEVNULL, capture_output=True, timeout=10, check=True, **platform_compat.sp_kwargs(),
        )
        priv = k.read_text(encoding="ascii")
        pub_parts = k.with_suffix(".pub").read_text(encoding="ascii").strip().split()
        blob = base64.b64decode(pub_parts[1], validate=True)
        fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
        return f"{pub_parts[0]} {pub_parts[1]}", fp, priv


def data_dir():
    return hosts_store.data_dir()


def validate_unit(unit):
    if not UNIT.fullmatch(unit):
        raise ValueError("授权编号不合法，已停止操作。")
    return unit


def data_root(target):
    return hosts_store.host_data_dir(target)


def audit(unit, stop=False, *, target):
    """Read successful authentication events only for this service. Do not store log contents."""
    validate_unit(unit)
    cmd = r'''
import os, sys, json, time, subprocess as sp
name, stop, username = sys.argv[1:]
svc = name + ".service"
def state():
    return sp.run(["systemctl","--user","is-active",svc], capture_output=True,text=True).stdout.strip()
runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
root = os.path.join(runtime_dir, name)
if stop == "1" and state() not in ("inactive","failed"):
    sp.run(["systemctl","--user","stop",svc],stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    for _ in range(15):
        if state() in ("inactive","failed") and not os.path.exists(root):
            break
        time.sleep(0.1)
s = state()
if s not in ("inactive", "failed", "active", "activating","deactivating"):
    raise SystemExit("Cannot verify service")
result = {"closed":s in ("inactive","failed") and not os.path.exists(root), "ok":False}
try:
    rows=sp.check_output(["journalctl","--user","_SYSTEMD_USER_UNIT="+svc,"--no-pager",
                          "-o","json","--output-fields=MESSAGE"],timeout=6)
    for raw in rows.splitlines():
        row=json.loads(raw)
        msg=row.get("MESSAGE","")
        if isinstance(msg,str) and msg.startswith("Accepted publickey for " + username + " "):
            result["used"]=int(row["__REALTIME_TIMESTAMP"])/1000000
    result["ok"]=bool(rows.strip())
except Exception:
    pass
print(json.dumps(result))
'''
    user = gateway.target_config(target)["user"]
    out = gateway.owner(f"/usr/bin/python3 -IB - {unit} {int(stop)} {user}", cmd.encode(), target=target)
    return json.loads(out.splitlines()[-1])


def purge_remote(unit, extra_dirs, *, target):
    """Safely delete the remote workspace and extra directories when deleting a record."""
    validate_unit(unit)
    cfg = gateway.target_config(target)
    payload = PROBE.read_bytes() + f"\ndispatch_auto_purge({unit!r},{extra_dirs!r},{cfg!r})\n".encode("utf-8")
    cmd, env = gateway.owner_python_cmd(target)
    result = sp.run(cmd, input=payload, env=env,
                    stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=300, **platform_compat.sp_kwargs())
    if result.returncode:
        raise RuntimeError("无法连接组机清理工作目录，记录已保留。请检查网络后重试。")
    lines = result.stdout.decode(errors="replace").splitlines()
    data = json.loads(lines[-1]) if lines else {}
    if "error" in data:
        raise ValueError(data["error"])
    if not data.get("cleaned"):
        raise RuntimeError("未能确认组机工作目录已清理，记录已保留。")
    return data


def describe(error):
    if isinstance(error, sp.CalledProcessError):
        return "无法完成组机 SSH 或 Tailscale 操作。请检查网络、所选主机和 SSH 登录。"
    if isinstance(error, sp.TimeoutExpired):
        return "连接超时。请检查中转电脑到组机的网络。"
    return str(error)[:300] or "操作失败，请检查连接。"


class Session:
    def __init__(self):
        self.stop = threading.Event()
        self.changing = False
        self.changes = queue.Queue()
        self.writers = set()
        self.writers_lock = threading.Lock()

    def register_writer(self, writer):
        with self.writers_lock:
            self.writers.add(writer)

    def unregister_writer(self, writer):
        with self.writers_lock:
            self.writers.discard(writer)

    def close_all_writers(self, loop=None):
        with self.writers_lock:
            ws = list(self.writers)
        for w in ws:
            try:
                if loop is not None:
                    loop.call_soon_threadsafe(w.close)
                else:
                    w.close()
            except Exception:
                pass


class Listener:
    """Route a target's single TCP port by verified source IP (or private LAN wildcard)."""
    def __init__(self):
        self.routes = {}
        self.server = None

    def dispatch(self, reader, writer):
        addr = writer.get_extra_info("peername")
        if not addr:
            writer.close()
            return
        ip = addr[0]
        accept = self.routes.get(ip)
        if accept is None and "*" in self.routes:
            try:
                if ipaddress.IPv4Address(ip).is_private:
                    accept = self.routes["*"]
            except ValueError:
                accept = None
        if accept is None:
            writer.close()
        else:
            accept(reader, writer)


class Manager:
    def __init__(self, root, target):
        self.target = target
        self.config = gateway.target_config(target)
        self.root = Path(root)
        self.root.mkdir(exist_ok=True, parents=True)
        self.path = self.root / "history.json"
        self.events = queue.Queue()
        self.guard = threading.RLock()
        self.stop_event = threading.Event()
        self.workers = 0
        self.delete_after = set()
        self.sessions = {}
        self.listeners = {}
        self.et_tunnels = {}
        self._warn_last = {}
        self.loop = None
        self.rows = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        for unit, row in self.rows.items():
            validate_unit(unit)
            row_target = row.get("target") or self.target
            if row_target != self.target:
                raise ValueError("授权历史与目标主机不符。")
            row["target"] = self.target
            if row["state"] not in CLOSED:
                row["state"] = "待核实"

    def reload_config(self):
        with self.guard:
            self.config = gateway.target_config(self.target)

    @property
    def busy(self):
        return self.workers > 0

    @property
    def pending(self):
        with self.guard:
            return self.workers > sum(row["state"] == "使用中" for row in self.rows.values())

    def has_active(self):
        with self.guard:
            return self.workers > 0 or any(r["state"] not in CLOSED for r in self.rows.values())

    def event_loop(self):
        with self.guard:
            if self.loop is None:
                self.loop = asyncio.new_event_loop()
                self.listener_lock = asyncio.Lock()
                threading.Thread(target=self.loop.run_forever, daemon=True).start()
            return self.loop

    def shutdown(self):
        self.stop_event.set()
        while self.busy:
            time.sleep(.1)
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.loop.stop)

    def save(self, rows):
        tmp = self.root / f"history.{secrets.token_hex(4)}.tmp"
        try:
            tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            self.rows = rows
        finally:
            tmp.unlink(missing_ok=True)

    def update(self, unit, **fields):
        with self.guard:
            rows = self.rows.copy()
            rows[validate_unit(unit)] = dict(rows.get(unit, {}), **fields)
            self.save(rows)
            self.events.put(("row", unit))

    def snapshot(self):
        with self.guard:
            return {u: dict(r) for u, r in self.rows.items()}

    def package(self, unit):
        row = self.rows.get(validate_unit(unit), {})
        alias = validate_profile(row["profile_id"]) if "profile_id" in row else unit
        return self.root / (alias + ".zip")

    def _seal_code(self, profile_id, peer_id, code_payload):
        binding = json.dumps(["code", profile_id, self.target, peer_id]).encode("utf-8")
        raw = json.dumps(code_payload, ensure_ascii=False).encode("utf-8")
        return base64.b64encode(windows_protect(raw, binding)).decode("ascii")

    def _seal_et_room(self, profile_id, peer_id, room_cfg):
        binding = json.dumps(["et_room", profile_id, self.target, peer_id]).encode("utf-8")
        raw = json.dumps(room_cfg, ensure_ascii=False).encode("utf-8")
        return base64.b64encode(windows_protect(raw, binding)).decode("ascii")

    def _unseal_et_room(self, row):
        sealed = row.get("sealed_et_room")
        profile_id = row.get("profile_id")
        peer_id = row.get("peer_id") or ""
        if not sealed or not profile_id:
            return None
        binding = json.dumps(["et_room", profile_id, self.target, peer_id]).encode("utf-8")
        raw = windows_protect(base64.b64decode(sealed, validate=True), binding, decrypt=True)
        return json.loads(raw.decode("utf-8"))

    def get_et_live_stats(self, unit):
        with self.guard:
            tunnel = self.et_tunnels.get(unit)
        if tunnel is None:
            return None
        return tunnel.query_stats()

    def reset_et_binding(self, unit):
        validate_unit(unit)
        with self.guard:
            row = self.rows.get(unit)
            if not row or (row.get("net_mode") or "") != "easytier":
                raise ValueError("该记录不是 EasyTier 授权，无法重置设备绑定。")
            locked = bool(row.get("et_lock_device", True))
            dev = "EasyTier · 等待首台设备接入并锁定" if locked else "EasyTier · 凭码接入（不限设备）"
            self.update(
                unit,
                et_bound_id="",
                et_bound_name="",
                et_blocked_count=0,
                et_last_blocked="",
                device=dev,
            )
            session = self.sessions.get(unit)
            loop = self.loop
        if session is not None:
            session.close_all_writers(loop)

    def set_et_lock(self, unit, lock_device: bool):
        validate_unit(unit)
        locked = bool(lock_device)
        disconnect_session = None
        loop = None
        with self.guard:
            row = self.rows.get(unit)
            if not row or (row.get("net_mode") or "") != "easytier":
                raise ValueError("该记录不是 EasyTier 授权。")
            bid = str(row.get("et_bound_id") or "").strip()
            bname = str(row.get("et_bound_name") or "").strip()
            if locked:
                if bid:
                    dev = f"EasyTier · {bname or '已绑定设备'}（已锁单机）"
                    self.update(unit, et_lock_device=True, device=dev)
                else:
                    # Previously unlocked with no bound device_id: clear stale display name and require fresh binding.
                    dev = "EasyTier · 等待首台设备接入并锁定"
                    self.update(unit, et_lock_device=True, et_bound_name="", device=dev)
                    disconnect_session = self.sessions.get(unit)
                    loop = self.loop
            else:
                dev = f"EasyTier · {bname}（不限设备）" if bname else "EasyTier · 凭码接入（不限设备）"
                self.update(unit, et_lock_device=False, device=dev)
        if disconnect_session is not None:
            disconnect_session.close_all_writers(loop)

    def get_connect_code(self, unit):
        row = self.snapshot().get(validate_unit(unit))
        if not row:
            raise ValueError("找不到该授权记录。")
        sealed = row.get("sealed_code")
        profile_id = row.get("profile_id")
        peer_id = row.get("peer_id") or ""
        if not sealed or not profile_id:
            raise ValueError("该旧版历史记录未包含连接码，请新建授权生成新版加密连接码。")
        binding = json.dumps(["code", profile_id, self.target, peer_id]).encode("utf-8")
        try:
            raw = windows_protect(base64.b64decode(sealed, validate=True), binding, decrypt=True)
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("无法解锁连接码，请在原中转机使用原账户或检查本地数据目录。") from exc
        data.setdefault("net_mode", row.get("net_mode") or "tailscale")
        return data

    def build_code(self, info, bind, port, client_private=None):
        """Create (or preserve on reopen) the AEAD-encrypted connection code."""
        ident = info.get("identity") or {}
        if ident.get("reused") and ident.get("sealed_code"):
            return
        if not client_private:
            return
        alias_id = validate_profile(info["profile_id"]) if "profile_id" in info else validate_unit(info["unit"])
        cfg = info.get("host_cfg") or gateway.target_config(self.target)
        def_alias = cfg.get("default_ssh_alias") or hosts_store.sanitize_alias(cfg["id"])
        tag = link_codec.make_tag(cfg.get("label", self.target), cfg.get("gpu_model", ""))
        kh = f"{alias_id} {gateway.ed25519(info['host'])}"
        cert_txt = info.get("certificate", "") if "profile_id" in info else ""
        et_room = info.get("et_room")
        link_host = et_room["hip"] if (info.get("net_mode") == "easytier" and et_room) else bind
        link_port = int(et_room["hp"]) if (info.get("net_mode") == "easytier" and et_room) else port
        encoded = link_codec.encode_link(
            alias=def_alias,
            hostname=link_host,
            user=cfg["user"],
            port=link_port,
            host_key_alias=alias_id,
            known_hosts=kh,
            cert_text=cert_txt,
            private_key=client_private,
            net_mode=info.get("net_mode", "tailscale"),
            tag=tag,
            et_config=et_room if info.get("net_mode") == "easytier" else None,
        )
        code_payload = {
            "token": encoded["token"],
            "short4": encoded["short4"],
            "tag": encoded["tag"],
            "net_mode": info.get("net_mode", "tailscale"),
        }
        sealed = self._seal_code(alias_id, ident.get("peer_id", ""), code_payload)
        ident.update(
            sealed_code=sealed,
            has_code=True,
            code_short=encoded["short4"],
            code_tag=encoded["tag"],
        )

    def activate(self, info, port):
        """Commit the new session and move the reusable identity in one history write."""
        unit = info["unit"]
        with self.guard:
            rows = self.rows.copy()
            source = info.get("source")
            if source:
                old = rows[source].copy()
                for field in ("profile_id", "sealed_profile", "sealed_code", "sealed_et_room", "has_code",
                              "public_key", "peer_id", "relay_ip", "reused"):
                    old.pop(field, None)
                old["archived"] = True
                rows[source] = old
            rows[unit] = dict(rows[unit], state="使用中", port=port, archived=False, **info.get("identity", {}))
            self.save(rows)
            self.events.put(("live", unit))

    def archive_event(self, unit, result):
        with self.guard:
            if unit not in self.rows:
                return
            row = self.rows[unit]
            used = max(row.get("used", 0), result.get("used", 0))
            fields = {"audit_ok": bool(result.get("ok")), "used": used}
            if any(row.get(k) != v for k, v in fields.items()):
                self.update(unit, **fields)

    def read_activity(self, unit):
        try:
            result = audit(unit, target=self.target)
            self.archive_event(unit, result)
            return result
        except Exception:
            self.archive_event(unit, {"ok": False})
            return None

    def delete_closed(self, unit, *, force=False):
        with self.guard:
            if self.rows[unit]["state"] not in CLOSED or (not force and self.pending and unit not in self.delete_after):
                raise RuntimeError("服务尚未确认关闭，暂不能删除。")
            path = self.package(unit)
            rows = self.rows.copy()
            del rows[unit]
            self.save(rows)
            self.events.put(("deleted", unit))
            try:
                path.unlink(missing_ok=True)
            except OSError:
                self.events.put(("error", "记录已删除，连接配置已失效。请关闭占用旧文件的程序后手动清理残留副本。"))

    def delete_record(self, unit):
        validate_unit(unit)
        with self.guard:
            row = self.rows.get(unit)
            if not row or row["state"] not in CLOSED:
                raise RuntimeError("服务尚未确认关闭，暂不能删除。")
        self.run_task(self.purge_and_delete, unit)

    def purge_and_delete(self, unit):
        row = self.snapshot().get(unit)
        if not row or row["state"] not in CLOSED:
            raise RuntimeError("记录状态已变化，请重新选择。")
        extra_dirs = hosts_store.resolve_row_extra_dirs(row, self.config)
        purge_remote(unit, extra_dirs, target=self.target)
        self.delete_closed(unit, force=True)

    def finish(self, unit, state):
        stopped = False
        try:
            result = audit(unit, stop=True, target=self.target)
            self.archive_event(unit, result)
            if not result["closed"]:
                raise RuntimeError("组机仍未确认服务停止。")
            self.update(unit, state=state, ended=time.time())
            stopped = True
            if not self.rows[unit].get("profile_id"):
                self.package(unit).unlink(missing_ok=True)
            if unit in self.delete_after:
                extra_dirs = hosts_store.resolve_row_extra_dirs(self.rows[unit], self.config)
                purge_remote(unit, extra_dirs, target=self.target)
                self.delete_closed(unit, force=True)
        except Exception as exc:
            if not stopped and unit in self.rows and self.rows[unit]["state"] not in CLOSED:
                self.update(unit, state="待核实")
                self.events.put(("error", "请检查该条记录并重试收回。" + describe(exc)))
            else:
                self.events.put(("error", "授权已停止，但未能完成组机目录清理，记录已保留。" + describe(exc)))
        finally:
            self.delete_after.discard(unit)

    def recover(self):
        """A previous UI disappeared. Never restart a listener automatically."""
        for unit, row in self.snapshot().items():
            if row["state"] == "待核实":
                self.finish(unit, "已到期" if row["expires"] is not None and time.time() >= row["expires"] else "已撤销")

    def run_task(self, fn, *args):
        with self.guard:
            if self.pending or self.stop_event.is_set():
                raise RuntimeError("请等待正在开通或回收的操作完成。")
            self.workers += 1

        def work():
            try:
                fn(*args)
            except Exception as error:
                self.events.put(("error", describe(error)))
            finally:
                with self.guard:
                    self.workers -= 1
                self.events.put(("ready", ""))
        threading.Thread(target=work, daemon=True).start()

    def revoke(self, unit, delete=False):
        with self.guard:
            session = self.sessions.get(validate_unit(unit))
            if session is not None:
                if self.rows[unit]["state"] != "使用中":
                    raise ValueError("正在开通或收回，请稍候。")
                if delete:
                    self.delete_after.add(unit)
                session.stop.set()
                self.update(unit, state="收回中")
            elif not self.pending and self.rows[unit]["state"] == "待核实":
                if delete:
                    self.delete_after.add(unit)
                self.run_task(self.finish, unit, "已撤销")
            else:
                raise ValueError("记录状态已变化，请重新选择。")

    def adjust(self, unit, revision, minutes, unlimited):
        with self.guard:
            row = self.rows.get(validate_unit(unit))
            session = self.sessions.get(unit)
            if (not row or row["state"] != "使用中" or session is None
                    or (session.stop.is_set() or self.stop_event.is_set()) or session.changing or revision != row["revision"]
                    or (row["expires"] is not None and row["expires"] <= time.time())):
                raise ValueError("授权状态已变化，只有使用中的授权可以调整。")
            if type(unlimited) is not bool or type(minutes) is not int or type(revision) is not int:
                raise ValueError("有效期格式错误。")
            if unlimited:
                if minutes != 0 or row["expires"] is None:
                    raise ValueError("请重新选择有效期。")
            elif not 1 <= minutes <= 525600:
                raise ValueError("每次可增加 1 至 525600 分钟。")
            session.changing = True
            session.changes.put(("time", unit, revision + 1, minutes * 60))

    def adjust_gpus(self, unit, revision, gpus):
        with self.guard:
            row = self.rows.get(validate_unit(unit))
            session = self.sessions.get(unit)
            if (not row or row["state"] != "使用中" or session is None
                    or (session.stop.is_set() or self.stop_event.is_set()) or session.changing or revision != row["revision"]
                    or (row["expires"] is not None and row["expires"] <= time.time())):
                raise ValueError("授权状态已变化，只有使用中的授权可以调整显卡。")
            gateway.validate_cards(self.target, gpus)
            if gpus == row.get("gpus"):
                raise ValueError("显卡选择未发生变化。")
            session.changing = True
            session.changes.put(("gpus", unit, revision + 1, gpus))

    async def apply_change(self, info, session, rev, seconds):
        unit = info["unit"]
        before = time.monotonic()
        original = info["deadline"]
        try:
            _, unlimited, left, _ = await asyncio.to_thread(gateway.timer_request, unit, rev, seconds, target=self.target)
            with self.guard:
                now = time.monotonic()
                row = self.rows[unit]
                if ((session.stop.is_set() or self.stop_event.is_set()) or row["state"] != "使用中"
                        or (original is not None and now >= original)):
                    raise ValueError("授权已结束，不能继续延期。")
                limit = None if unlimited else (original if original is not None else before) + seconds
                if limit is not None and (limit <= now or limit > now + left + 3):
                    raise ValueError("组机与本机剩余时间不符。")
                expires = None if unlimited else time.time() + limit - now
                fields = dict(expires=expires, minutes=None if unlimited else max(1, round((expires - row["created"]) / 60)),
                              revision=rev, adjusted=time.time(), keep_error=False)
                self.update(unit, **fields)
                info.update(deadline=limit, revision=rev, keep_at=before)
                self.events.put(("adjusted", unit))
        except Exception as exc:
            if not (session.stop.is_set() or self.stop_event.is_set()):
                self.events.put(("error", "未能核实新的期限，不能按新期限继续使用。请检查网络并重试。\n" + describe(exc)))
        finally:
            session.changing = False
            self.events.put(("row", unit))

    async def apply_gpu_change(self, info, session, rev, new_gpus):
        unit = info["unit"]
        before = time.monotonic()
        old_set = set(str(info.get("gpus", "")).split(","))
        new_set = set(new_gpus.split(","))
        removed = bool(old_set - new_set)
        try:
            _, _, _, remote_gpus = await asyncio.to_thread(gateway.timer_request, unit, rev, gpus=new_gpus, target=self.target)
            with self.guard:
                row = self.rows[unit]
                if (session.stop.is_set() or self.stop_event.is_set()) or row["state"] != "使用中":
                    raise ValueError("授权已结束，不能继续调整显卡。")
                self.update(unit, gpus=remote_gpus, revision=rev, adjusted=time.time(), keep_error=False)
                info.update(gpus=remote_gpus, revision=rev, keep_at=before)
                self.events.put(("gpus_adjusted", json.dumps({"unit": unit, "gpus": remote_gpus, "removed": removed})))
        except Exception as exc:
            if not (session.stop.is_set() or self.stop_event.is_set()):
                self.events.put(("error", "未能确认新的显卡权限。请检查网络并重试。\n" + describe(exc)))
        finally:
            session.changing = False
            self.events.put(("row", unit))

    def reopen_check(self, unit):
        rows = self.snapshot()
        row = rows.get(validate_unit(unit))
        if not row or row["state"] not in CLOSED:
            raise ValueError("只能从已结束的记录再次开通。")
        if row.get("archived"):
            raise ValueError("这是过往工作目录的历史。请选择“全部”中的授权记录。")
        if not row.get("public_key") or not row.get("profile_id"):
            raise ValueError("该旧版记录未保存可复用凭据，请直接新建授权。")
        return row

    def grant(self, peer_ip, who, purpose, minutes, role, gpus="0", memory=24, cpu=8, share=False, *,
              extra_dir_ids=None, demo_seconds=0, unlimited=False, expected_peer_id=None, source=None,
              net_mode="tailscale", lan_bind="", et_lock_device=True, et_relay=""):
        self.reload_config()
        gateway.validate_cards(self.target, gpus)
        cfg_extras = list(self.config.get("extra_dirs") or [])
        by_id = {e["id"]: e for e in cfg_extras}
        if extra_dir_ids is None:
            if share:
                if not cfg_extras:
                    raise ValueError(f"{self.config['label']} 未配置附加目录，仅提供主工作目录。")
                selected_ids = ["Share"] if "Share" in by_id else [cfg_extras[0]["id"]]
            else:
                selected_ids = []
        else:
            selected_ids = []
            for eid in extra_dir_ids:
                es = str(eid or "").strip()
                if not es:
                    continue
                if es not in by_id:
                    raise ValueError(f"{self.config['label']} 未配置附加目录：{es}")
                if es not in selected_ids:
                    selected_ids.append(es)
        nm_raw = str(net_mode or "tailscale").lower()
        default_who = "EasyTier 借用人" if nm_raw == "easytier" else ("局域网设备" if nm_raw == "lan" else "")
        who_clean = str(who or "").strip() or default_who
        purpose_clean = str(purpose or "").strip() or ("自用" if role == "自用" else "共享使用")
        if (not who_clean or type(unlimited) is not bool or type(minutes) is not int
                or not (minutes == 0 if unlimited else 1 <= minutes <= 525600)):
            raise ValueError("请填写使用人和 1 至 525600 分钟的时长，或勾选不过期。")

        previous = {}
        if source:
            previous = self.reopen_check(source)
            net_mode = previous.get("net_mode") or "tailscale"
            peer_ip = previous.get("peer") or peer_ip
            if net_mode == "lan" and not lan_bind:
                lan_bind = previous.get("relay_ip") or ""

        net_mode = str(net_mode or "tailscale").lower()
        if net_mode not in ("tailscale", "lan", "easytier"):
            net_mode = "tailscale"
        client_private = None
        if previous:
            key = previous["public_key"]
            fingerprint = previous["fingerprint"]
        else:
            key, fingerprint, client_private = make_ephemeral_key()

        identity = {}
        profile = None
        et_room = None
        if demo_seconds:
            if source:
                raise ValueError("回环自检不能使用正式授权。")
            bind = peer = "127.0.0.1"
            device = "本机回环测试"
            net_mode = "lan"
        elif net_mode == "easytier":
            easytier_engine.ensure_easytier_installed(allow_download=True)
            prev_room = self._unseal_et_room(previous) if previous else None
            if previous and prev_room is None:
                raise ValueError("无法解锁原 EasyTier 通道配置，请新建授权。")
            if previous:
                et_lock_device = bool(previous.get("et_lock_device", True))
                et_room = easytier_engine.make_room_config(
                    previous["profile_id"], prev_room.get("peers") or [],
                    lock_device=et_lock_device, existing=prev_room,
                )
            else:
                relays = easytier_engine.pick_relays_for_grant(et_relay)
                et_room = easytier_engine.make_room_config(
                    f"{self.target}:{who_clean}", relays, lock_device=bool(et_lock_device),
                )
            bind = "127.0.0.1"
            peer = f"{et_room['hip']}:{et_room['hp']}"
            peer_id = f"et:{et_room['n']}"
            bound_id = str(previous.get("et_bound_id") or "") if previous else ""
            bound_name = str(previous.get("et_bound_name") or "") if previous else ""
            if et_lock_device:
                device = f"EasyTier · {bound_name}（已锁单机）" if bound_name else "EasyTier · 等待首台设备接入并锁定"
            else:
                device = f"EasyTier · {bound_name}（不限设备）" if bound_name else "EasyTier · 凭码接入（不限设备）"
            profile, identity = prepare(self.root, previous, key, peer, peer_id, bind, self.target)
            sealed_et = self._seal_et_room(identity["profile_id"], peer_id, et_room)
            identity.update(
                public_key=key,
                peer_id=peer_id,
                net_mode="easytier",
                sealed_et_room=sealed_et,
                et_lock_device=bool(et_lock_device),
                et_relays=list(et_room["peers"]),
                et_host_vip=et_room["hip"],
                et_bound_id=bound_id,
                et_bound_name=bound_name,
                et_blocked_count=0,
                et_last_blocked="",
            )
        elif net_mode == "lan":
            bind, peer = validate_lan_pair(lan_bind, peer_ip)
            if any(row["peer"] == peer and (row.get("net_mode") or "tailscale") == "lan"
                   and row.get("relay_ip") == bind and row["state"] not in CLOSED
                   for row in self.snapshot().values()):
                raise ValueError("该局域网通道已有生效中的授权，请指定对方具体 IP 或先结束原授权。")
            peer_id = f"lan:{bind}:{peer}"
            if previous and previous.get("peer_id", peer_id) != peer_id:
                raise ValueError("原局域网配置已变化，请新建授权。")
            device = f"局域网 · {peer}" if peer != "*" else "局域网 · 同网段设备"
            profile, identity = prepare(self.root, previous, key, peer, peer_id, bind, self.target)
            identity.update(public_key=key, peer_id=peer_id, net_mode="lan")
        else:
            peer = str(peer_ip or "").strip()
            if any(row["peer"] == peer and row["state"] not in CLOSED for row in self.snapshot().values()):
                raise ValueError("该设备在此目标上已有授权。请先结束原授权，或选择另一台主机。")
            node, bind, is_self, ts_status = check_tailscale_peer(peer)
            if ((expected_peer_id is not None and node["ID"] != expected_peer_id)
                    or previous.get("peer_id", node["ID"]) != node["ID"]):
                raise ValueError("Tailscale 设备标识已变化。请刷新设备列表后新建授权。")
            maybe_remember_device_alias(node["ID"], who, (not is_self) and is_generic_peer_host(node.get("HostName")))
            device = resolve_peer_label(node, ts_status, fallback_who=who)
            profile, identity = prepare(self.root, previous, key, peer, node["ID"], bind, self.target)
            identity.update(public_key=key, peer_id=node["ID"], net_mode="tailscale")

        if previous and previous.get("sealed_code"):
            identity.update(
                sealed_code=previous["sealed_code"],
                has_code=True,
                code_short=previous.get("code_short", ""),
                code_tag=previous.get("code_tag", ""),
            )

        session = Session()
        unit = None
        try:
            with gateway.lease(key, (0 if unlimited else demo_seconds or minutes * 60), bool(demo_seconds),
                               gpus, memory, cpu, False, managed=True, profile=profile,
                               profile_id=identity.get("profile_id"), target=self.target,
                               extra_dir_ids=selected_ids) as info:
                unit = validate_unit(info["unit"])
                with self.guard:
                    self.sessions[unit] = session
                info.update(
                    source=source,
                    identity=identity,
                    client_private=client_private,
                    net_mode=net_mode,
                    et_room=et_room,
                )
                created = time.time()
                expires = None if unlimited else created + (info["deadline"] - time.monotonic())
                granted_extras = [
                    {
                        "id": ed["id"],
                        "name": ed["name"],
                        "path": ed["path"],
                        "mount": ed["mount"],
                        "require_mount": bool(ed.get("require_mount", False)),
                    }
                    for ed in (info.get("extra_dirs") or [])
                ]
                extra_row = {}
                if net_mode == "easytier" and et_room:
                    extra_row.update(
                        et_lock_device=bool(et_lock_device),
                        et_relays=list(et_room["peers"]),
                        et_host_vip=et_room["hip"],
                        et_bound_id=identity.get("et_bound_id", ""),
                        et_bound_name=identity.get("et_bound_name", ""),
                        et_blocked_count=0,
                        et_last_blocked="",
                    )
                self.update(unit, who=who_clean, purpose=purpose_clean, role=role, target=self.target,
                            minutes=None if unlimited else minutes, revision=0, keep_error=False, peer=peer,
                            net_mode=net_mode, fingerprint=fingerprint, device=device, gpus=gpus,
                            memory=memory, cpu=cpu, share=bool(granted_extras), extra_dirs=granted_extras,
                            created=created, expires=expires, used=0, audit_ok=None,
                            state="开通中", ended=0, archived=True, **extra_row)
                port = 0 if demo_seconds else (int(et_room["hp"]) if (net_mode == "easytier" and et_room) else int(self.config["port"]))
                asyncio.run_coroutine_threadsafe(self.bridge(info, bind, peer, port), self.event_loop()).result()
        finally:
            if et_room is not None:
                easytier_engine.release_room_reservation(et_room)
            if unit is not None:
                with self.guard:
                    self.sessions.pop(unit, None)
                row = self.snapshot().get(unit)
                if row:
                    reason = "已撤销" if (session.stop.is_set() or self.stop_event.is_set()) else (
                        "已到期" if row["expires"] is not None and time.time() >= row["expires"] - 0.5 else "已停止")
                    self.finish(unit, reason)

    async def bridge(self, info, bind, peer, port):
        unit = info["unit"]
        session = self.sessions[unit]
        running = set()
        accepting = False
        activity = asyncio.Event()
        info["keep_at"] = time.monotonic()
        changing = None

        async def keep_alive():
            while True:
                await asyncio.sleep(2)
                if info["deadline"] is not None or time.monotonic() - info["keep_at"] < 90:
                    continue
                rev, sent = info["revision"], time.monotonic()
                try:
                    remote_rev, unlimited, left, _ = await asyncio.to_thread(gateway.timer_request, unit, target=self.target)
                    if rev != info["revision"] or session.changing:
                        continue
                    if remote_rev != rev or not unlimited:
                        self.events.put(("error", "组机有效期与本机不一致，已停止中转。"))
                        session.stop.set()
                        return
                    info["keep_at"] = sent
                    if self.snapshot()[unit].get("keep_error"):
                        self.update(unit, keep_error=False)
                except Exception:
                    if rev == info["revision"] and not self.snapshot()[unit].get("keep_error"):
                        self.update(unit, keep_error=True)
                    await asyncio.sleep(20)

        is_et = info.get("net_mode") == "easytier"
        et_room = info.get("et_room") or {}
        route_key = "127.0.0.1" if is_et else peer
        et_tunnel = None

        async def verified_relay(reader, writer):
            session.register_writer(writer)
            try:
                relay_peer_label = peer
                if is_et:
                    try:
                        did, dname = await easytier_engine.read_handshake_async(reader, et_room["s"], timeout=8.0)
                    except Exception:
                        return
                    allowed = True
                    reject_msg = ""
                    warn_msg = ""
                    with self.guard:
                        row = self.rows.get(unit) or {}
                        lock_on = bool(row.get("et_lock_device", True))
                        bound_id = str(row.get("et_bound_id") or "")
                        bound_name = str(row.get("et_bound_name") or "")
                        if lock_on:
                            if not bound_id:
                                self.update(
                                    unit,
                                    et_bound_id=did,
                                    et_bound_name=dname,
                                    device=f"EasyTier · {dname}（已锁单机）",
                                )
                            elif did != bound_id:
                                allowed = False
                                cnt = int(row.get("et_blocked_count") or 0) + 1
                                self.update(
                                    unit,
                                    et_blocked_count=cnt,
                                    et_last_blocked=f"{dname}",
                                )
                                reject_msg = (
                                    f"设备未授权：该连接码已锁定至「{bound_name or '首台设备'}」，"
                                    f"当前设备「{dname}」已被拦截。如需更换电脑，请联系机主点击「重置设备绑定」。"
                                )
                                wkey = (unit, did)
                                now_m = time.monotonic()
                                if now_m - self._warn_last.get(wkey, 0.0) >= 30.0:
                                    self._warn_last[wkey] = now_m
                                    warn_msg = f"已拦截第 {cnt} 次未授权接入：设备「{dname}」尝试使用已锁定至「{bound_name}」的连接码（{unit}）。"
                        else:
                            if row.get("et_bound_name") != dname:
                                self.update(
                                    unit,
                                    et_bound_name=dname,
                                    device=f"EasyTier · {dname}（不限设备）",
                                )
                    await easytier_engine.write_handshake_reply_async(writer, allowed, reject_msg)
                    if warn_msg:
                        self.events.put(("warn", warn_msg))
                    if not allowed:
                        return
                    if et_tunnel is not None:
                        et_tunnel.invalidate_stats()
                    relay_peer_label = "127.0.0.1"
                elif info.get("profile_id") and info.get("net_mode", "tailscale") == "tailscale":
                    node, current_bind = await asyncio.to_thread(tailnet_endpoint, peer)
                    if node["ID"] != info["identity"]["peer_id"] or current_bind != bind:
                        return
                if not (session.stop.is_set() or self.stop_event.is_set()):
                    await gateway.relay(reader, writer, info, relay_peer_label)
            except (OSError, ValueError, sp.SubprocessError):
                return
            finally:
                session.unregister_writer(writer)
                writer.close()

        def accept(reader, writer):
            addr = writer.get_extra_info("peername")
            if not accepting or not addr or (session.stop.is_set() or self.stop_event.is_set()) or len(running) >= 24:
                writer.close()
                return
            if is_et:
                if addr[0] != "127.0.0.1":
                    writer.close()
                    return
            elif peer == "*":
                try:
                    if not ipaddress.IPv4Address(addr[0]).is_private:
                        writer.close()
                        return
                except ValueError:
                    writer.close()
                    return
            elif addr[0] != peer:
                writer.close()
                return
            activity.set()
            task = asyncio.create_task(verified_relay(reader, writer))
            running.add(task)
            task.add_done_callback(lambda t: (running.discard(t), activity.set()))

        async def watch():
            while True:
                try:
                    await asyncio.wait_for(activity.wait(), timeout=12 if running else 90)
                except asyncio.TimeoutError:
                    pass
                await asyncio.sleep(1.5)
                activity.clear()
                result = await asyncio.to_thread(self.read_activity, unit)
                if result and result["closed"]:
                    session.stop.set()
                    return

        endpoint = (bind, port or unit)
        async with self.listener_lock:
            listener = self.listeners.get(endpoint)
            if listener is None:
                listener = Listener()
                listener.server = await asyncio.start_server(listener.dispatch, bind, port)
                self.listeners[endpoint] = listener
            if route_key in listener.routes:
                raise ValueError("此来源通道在目标上已有活跃授权，请指定具体 IP 或先结束原授权。")
            listener.routes[route_key] = accept
        watcher = asyncio.create_task(watch())
        keeper = asyncio.create_task(keep_alive())
        try:
            actual = listener.server.sockets[0].getsockname()[1]
            if is_et:
                et_room["hp"] = actual
                et_tunnel = easytier_engine.HostTunnel(et_room, unit)
                await asyncio.to_thread(et_tunnel.start)
                with self.guard:
                    self.et_tunnels[unit] = et_tunnel
            if (session.stop.is_set() or self.stop_event.is_set()):
                return
            self.build_code(
                info, bind, actual,
                client_private=info.pop("client_private", None),
            )
            self.activate(info, actual)
            accepting = True
            et_check_at = time.monotonic() + 2.0
            et_restarts = 0
            while not (session.stop.is_set() or self.stop_event.is_set()):
                now = time.monotonic()
                if info["deadline"] is not None:
                    if now >= info["deadline"]:
                        break
                elif now - info["keep_at"] >= 900:
                    self.events.put(("error", "连续 15 分钟无法确认组机状态，已停止中转。"))
                    break
                if et_tunnel is not None and now >= et_check_at:
                    et_check_at = now + 2.0
                    if not et_tunnel.alive():
                        if et_restarts < 5:
                            et_restarts += 1
                            try:
                                await asyncio.to_thread(et_tunnel.restart)
                                self.events.put(("row", unit))
                            except Exception as exc:
                                self.events.put(("error", f"EasyTier 通道意外退出，第 {et_restarts} 次自恢复失败：{describe(exc)}"))
                                et_check_at = time.monotonic() + min(15.0, 2.0 * et_restarts)
                        else:
                            self.events.put(("error", "EasyTier 通道多次异常退出且无法恢复，已停止该授权中转。"))
                            break
                if changing is None or changing.done():
                    try:
                        kind, key, rev, payload = session.changes.get_nowait()
                        if key == unit:
                            if kind == "time":
                                changing = asyncio.create_task(self.apply_change(info, session, rev, payload))
                            elif kind == "gpus":
                                changing = asyncio.create_task(self.apply_gpu_change(info, session, rev, payload))
                    except queue.Empty:
                        pass
                await asyncio.sleep(0.15)
            self.update(unit, state="收回中")
        finally:
            accepting = False
            if et_tunnel is not None:
                with self.guard:
                    self.et_tunnels.pop(unit, None)
                await asyncio.to_thread(et_tunnel.stop)
            async with self.listener_lock:
                listener.routes.pop(route_key, None)
                last = not listener.routes
                if last:
                    self.listeners.pop(endpoint)
                    listener.server.close()
                    if hasattr(listener.server, "abort_clients"):
                        listener.server.abort_clients()
            watcher.cancel()
            keeper.cancel()
            if changing:
                changing.cancel()
            for t in list(running):
                t.cancel()
            await asyncio.gather(watcher, keeper, *([changing] if changing else []), *running, return_exceptions=True)
            session.changing = False
            if last:
                await listener.server.wait_closed()
