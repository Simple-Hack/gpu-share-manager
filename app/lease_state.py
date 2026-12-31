"""Shared lease state and public fields for online and offline readers."""
CLOSED = {"已撤销", "已到期", "已停止"}
_PRIVATE_FIELDS = frozenset({
    "public_key", "peer_id", "sealed_profile", "sealed_code", "sealed_et_room",
    "relay_ip", "ts_backup_peer_id", "ts_backup_bind", "workspace_origin",
})


def public_row(row):
    """列表只展示公开状态，离线读取历史也不返回封存的连接配置。"""
    return {k: v for k, v in row.items() if k not in _PRIVATE_FIELDS}


def describe(error):
    import subprocess as sp

    if isinstance(error, sp.CalledProcessError):
        return "无法完成组机 SSH 或 Tailscale 操作。请检查网络、所选主机和 SSH 登录。"
    if isinstance(error, sp.TimeoutExpired):
        return "连接超时。请检查中转电脑到组机的网络。"
    return str(error)[:300] or "操作失败，请检查连接。"
