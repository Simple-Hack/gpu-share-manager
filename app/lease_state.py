"""Shared lease state and public fields for online and offline readers."""
import hosts_store

CLOSED = {"已撤销", "已到期", "已停止"}
_PRIVATE_FIELDS = (
    "public_key", "peer_id", "sealed_profile", "sealed_code", "sealed_et_room",
    "relay_ip", "ts_backup_peer_id", "ts_backup_bind", "workspace_origin",
)


def _strip_private(row):
    for key in _PRIVATE_FIELDS:
        row.pop(key, None)
    return row


def public_row(row):
    """列表只展示公开状态，离线读取历史也不返回封存的连接配置。"""
    return _strip_private(dict(row))


def describe(error):
    import subprocess as sp

    if isinstance(error, sp.CalledProcessError):
        return "无法完成组机 SSH 或 Tailscale 操作。请检查网络、所选主机和 SSH 登录。"
    if isinstance(error, sp.TimeoutExpired):
        return "连接超时。请检查中转电脑到组机的网络。"
    return str(error)[:300] or "操作失败，请检查连接。"


def _apply_alias(row, key, alias):
    from request_info import is_generic_peer_host

    base = str(row.get(key + "_base") or "").strip()
    current = base or str(row.get(key) or "")
    if is_generic_peer_host(current) or alias.lower() == current.lower():
        row[key] = alias
    elif base or alias.lower() not in current.lower():
        row[key] = f"{alias} ({current})"


def state_lists(hosts, managers, aliases, *, include_transport):
    """Build both lists from one snapshot per manager. Do not hold its guard over tunnel I/O."""
    rows, counts = [], {}
    for target, manager in managers.items():
        cfg = hosts.get(target, manager.config)
        with manager.guard:
            snapshot = [(u, dict(r), bool(manager.sessions.get(u) and manager.sessions[u].changing))
                        for u, r in manager.rows.items()]
        active = 0
        for unit, row, changing in snapshot:
            if row["state"] not in CLOSED:
                active += 1
            tunnel = None
            if row["state"] == "使用中" and (row.get("net_mode") == "easytier" or row.get("backup_mode") == "easytier"):
                tunnel = manager.get_et_live_stats(unit)
            workspace = row.get("workspace_origin") or cfg
            pid = str(row.get("peer_id") or "")
            backup = str(row.get("ts_backup_peer_id") or "")
            if pid and aliases.get(pid, "").strip():
                _apply_alias(row, "device", aliases[pid].strip())
            if backup and aliases.get(backup, "").strip():
                _apply_alias(row, "ts_backup_device", aliases[backup].strip())
            extras = hosts_store.resolve_row_extra_dirs(row, cfg)
            for extra in extras:
                if "mount" not in extra:
                    extra["mount"] = hosts_store.extra_dir_sandbox_mount(
                        extra, cfg.get("home", ""), cfg.get("readonly_binds")
                    )
            _strip_private(row)
            row.update(
                can_rename_device=bool(pid or backup),
                device_alias=aliases.get(pid or backup, "").strip(),
                unit=unit,
                target=target,
                host_label=cfg.get("label", target),
                host_home=workspace["home"],
                workspace_root=workspace["workspace_root"],
                extra_dirs=extras,
                host_port=cfg.get("port", 24090),
                gpu_model=cfg.get("gpu_model", ""),
            )
            if include_transport:
                row["transport"] = cfg.get("transport", "ssh")
            row["changing"] = changing
            row["et_tunnel"] = tunnel
            rows.append(row)
        counts[target] = active
    rows.sort(key=lambda r: r["created"], reverse=True)
    host_list = [dict(cfg, available=hid in managers, active_count=counts.get(hid, 0))
                 for hid, cfg in hosts.items()]
    return rows, host_list
