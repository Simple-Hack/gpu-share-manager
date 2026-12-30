"""Helper for build_setup.ps1: pack Windows payload.zip, Linux portable tarball, manifest.json & SHA256SUMS.txt."""
import datetime
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import zipfile


def cmd_pack(root_dir: str, out_zip: str, embed_py_zip: str = "", uninstall_exe: str = "", easytier_win_zip: str = ""):
    root = Path(root_dir)
    out = Path(out_zip)
    exe_list = [p for p in root.glob("*.exe") if p.is_file() and "Setup" not in p.name]
    if len(exe_list) != 1:
        raise SystemExit(f"Expected 1 main exe in {root}, found {exe_list}")
    main_exe = exe_list[0]
    files = [(main_exe, main_exe.name)]
    if uninstall_exe and uninstall_exe.lower() not in ("none", "null"):
        uexe = Path(uninstall_exe)
        if not uexe.is_file():
            raise SystemExit(f"Uninstall exe not found: {uexe}")
        files.append((uexe, "uninstall.exe"))
    win_cli = root / "installer" / "windows" / "gpu-share.cmd"
    if win_cli.is_file():
        files.append((win_cli, "gpu-share.cmd"))
    for p in sorted((root / "app").iterdir()):
        if p.is_file() and p.suffix.lower() in (".py", ".cs", ".xaml", ".ps1", ".ico"):
            files.append((p, f"app/{p.name}"))
    for p in sorted((root / "app" / "gateway").iterdir()):
        if p.is_file() and p.suffix.lower() == ".py":
            files.append((p, f"app/gateway/{p.name}"))
    web_dir = root / "app" / "web"
    if web_dir.is_dir():
        for p in sorted(web_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                files.append((p, rel))
    for p in sorted((root / "docs").glob("*.md")):
        if p.is_file():
            files.append((p, p.name))
    lic = root / "LICENSE"
    if lic.is_file():
        files.append((lic, "LICENSE"))
    out.unlink(missing_ok=True)
    embed_count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for src, arc in files:
            zf.write(src, arc)
        if embed_py_zip and embed_py_zip.lower() not in ("none", "null"):
            ep = Path(embed_py_zip)
            if not ep.is_file():
                raise SystemExit(f"Embedded Python zip not found: {ep}")
            with zipfile.ZipFile(ep, "r") as pyzf:
                for info in pyzf.infolist():
                    if info.is_dir():
                        continue
                    data = pyzf.read(info)
                    arc = "python/" + info.filename.lstrip("/")
                    if info.filename.endswith("._pth"):
                        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                        lines = text.splitlines()
                        if "..\\app" not in lines:
                            lines.insert(2 if len(lines) >= 2 else len(lines), "..\\app")
                        data = ("\r\n".join(lines) + "\r\n").encode("utf-8")
                    # Store already-compressed python3xx.zip directly for speed & size
                    comp = zipfile.ZIP_STORED if info.filename.endswith(".zip") else zipfile.ZIP_DEFLATED
                    zf.writestr(arc, data, compress_type=comp)
                    embed_count += 1
        et_count = 0
        if easytier_win_zip and easytier_win_zip.lower() not in ("none", "null"):
            etp = Path(easytier_win_zip)
            if not etp.is_file():
                raise SystemExit(f"EasyTier Windows zip not found: {etp}")
            wanted_et = {"easytier-core.exe", "easytier-cli.exe", "Packet.dll", "wintun.dll"}
            with zipfile.ZipFile(etp, "r") as etzf:
                for info in etzf.infolist():
                    if info.is_dir():
                        continue
                    fname = Path(info.filename).name
                    if fname not in wanted_et:
                        continue
                    zf.writestr(f"easytier/{fname}", etzf.read(info), compress_type=zipfile.ZIP_DEFLATED)
                    et_count += 1
    print(f"PAYLOAD_OK files={len(files)} embed_py_files={embed_count} easytier_files={et_count} bytes={out.stat().st_size}")


def _tar_add_text(tf: tarfile.TarFile, arcname: str, src: Path, mode: int = 0o644):
    raw = src.read_bytes().replace(b"\r\n", b"\n")
    ti = tarfile.TarInfo(name=arcname)
    ti.size = len(raw)
    ti.mode = mode
    ti.mtime = int(src.stat().st_mtime)
    ti.uid = 0
    ti.gid = 0
    ti.uname = ""
    ti.gname = ""
    tf.addfile(ti, io.BytesIO(raw))


def cmd_pack_linux(root_dir: str, out_tar: str, version: str):
    root = Path(root_dir)
    out = Path(out_tar)
    prefix = f"gpu-share-manager-linux-v{version}"
    linux_dir = root / "installer" / "linux"
    entries = [
        (linux_dir / "install.sh", f"{prefix}/install.sh", 0o755),
        (linux_dir / "uninstall.sh", f"{prefix}/uninstall.sh", 0o755),
        (linux_dir / "gpu-share", f"{prefix}/bin/gpu-share", 0o755),
        (linux_dir / "gpu-share.svg", f"{prefix}/gpu-share.svg", 0o644),
    ]
    for p in sorted((root / "app").iterdir()):
        if p.is_file() and p.suffix.lower() == ".py":
            entries.append((p, f"{prefix}/app/{p.name}", 0o644))
    for p in sorted((root / "app" / "gateway").iterdir()):
        if p.is_file() and p.suffix.lower() == ".py":
            entries.append((p, f"{prefix}/app/gateway/{p.name}", 0o644))
    web_dir = root / "app" / "web"
    if web_dir.is_dir():
        for p in sorted(web_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                entries.append((p, f"{prefix}/{rel}", 0o644))
    for p in sorted((root / "docs").glob("*.md")):
        if p.is_file():
            entries.append((p, f"{prefix}/docs/{p.name}", 0o644))
    for extra in ("LICENSE", "README.md", "README_EN.md"):
        ep = root / extra
        if ep.is_file():
            entries.append((ep, f"{prefix}/{extra}", 0o644))

    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    with tarfile.open(out, "w:gz", compresslevel=9) as tf:
        for src, arc, mode in entries:
            if not src.is_file():
                raise SystemExit(f"Missing Linux package file: {src}")
            _tar_add_text(tf, arc, src, mode=mode)
    sha = hashlib.sha256(out.read_bytes()).hexdigest().lower()
    print(f"LINUX_TAR_OK files={len(entries)} bytes={out.stat().st_size} sha256={sha}")


def cmd_manifest(root_dir: str, setup_exe: str, linux_tar: str, version: str, repo: str, force_str: str, force_below: str, force_hours: str):
    root = Path(root_dir)
    setup_path = Path(setup_exe)
    linux_path = Path(linux_tar)
    win_sha = hashlib.sha256(setup_path.read_bytes()).hexdigest().lower()
    lin_sha = hashlib.sha256(linux_path.read_bytes()).hexdigest().lower()
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    notes = "\n".join([
        "- 显卡监控全新重构：算力利用率与显存占用分卡独立绘图，支持双图联动悬停、多卡自动精简防杂乱、跨天日期刻度与更清晰的缺采提示，显存进程列表新增启动时间与已运行时长，切监控页保留左侧导航栏。",
        "- 左侧边栏大幅精简：授权记录压缩为清爽 2 行卡片防截断，低频项统一收进左下角独立「设置」中心（主题色、深色模式、开机自启、自动恢复、Tailscale 分享、版本更新与 GitHub）。",
        "- 新增开机自启与可选自动恢复：Windows 支持开机静默启动到托盘持续监控（卸载自动清理），Linux 支持切换 systemd --user 自启；可选开启「启动时自动恢复未关闭的授权」，仅恢复因关机/重启/异常退出中断且未过期的授权（原连接码直接复用，手动撤销或彻底退出绝不恢复）。",
        "- 连接与易用性优化：修复 EasyTier 与 VS Code Remote-SSH 连通、运行中动态加卡立即刷新、新增自定义主机别名与远端目录自动补全、编辑页右上角快捷返回，并精简上手教程与文档。",
    ])
    win_url = f"https://github.com/{repo}/releases/download/v{version}/{setup_path.name}"
    lin_url = f"https://github.com/{repo}/releases/download/v{version}/{linux_path.name}"
    data = {
        "manifest_version": 2,
        "latest": version,
        "released_at": now_utc,
        "channel": "stable",
        "force": force_str.lower() == "true",
        "force_below": None if force_below.strip().lower() in ("", "none", "null") else force_below.strip(),
        "force_versions": [],
        "force_after_hours": int(force_hours),
        "message": f"GPU 共享管理器 v{version}（Windows + Linux 双平台版）已发布：覆盖安装自动完整保留 data/ 配置与历史记录。",
        "release_notes": notes,
        "release_url": f"https://github.com/{repo}/releases/tag/v{version}",
        "installer_name": setup_path.name,
        "installer_url": win_url,
        "installer_sha256": win_sha,
        "platforms": {
            "windows": {
                "name": setup_path.name,
                "url": win_url,
                "sha256": win_sha,
                "size": setup_path.stat().st_size,
            },
            "linux": {
                "name": linux_path.name,
                "url": lin_url,
                "sha256": lin_sha,
                "size": linux_path.stat().st_size,
            },
        },
    }
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    (root / "dist" / "manifest.json").write_text(text, encoding="utf-8")
    (root / "manifest.json").write_text(text, encoding="utf-8")
    sums = f"{win_sha}  {setup_path.name}\n{lin_sha}  {linux_path.name}\n"
    (root / "dist" / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    print(f"BUILD_OK: win={setup_path.name} ({setup_path.stat().st_size}B) sha256={win_sha}")
    print(f"BUILD_OK: linux={linux_path.name} ({linux_path.stat().st_size}B) sha256={lin_sha}")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "pack":
        cmd_pack(
            sys.argv[2],
            sys.argv[3],
            sys.argv[4] if len(sys.argv) > 4 else "",
            sys.argv[5] if len(sys.argv) > 5 else "",
            sys.argv[6] if len(sys.argv) > 6 else "",
        )
    elif mode == "pack-linux":
        cmd_pack_linux(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "manifest":
        cmd_manifest(*sys.argv[2:10])
    else:
        raise SystemExit(f"Unknown mode: {mode}")
