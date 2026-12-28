<div align="center">

# GPU 共享管理器

[![Download](https://img.shields.io/github/v/release/paperlark/gpu-share-manager?color=2672E4&label=Download)](https://github.com/paperlark/gpu-share-manager/releases/latest)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6)]()
[![Linux](https://img.shields.io/badge/Linux-Desktop%20%2F%20Server%20%2F%20CLI-156B3D)]()
[![License](https://img.shields.io/badge/License-MIT%20%2B%20No%20Claude%20(MITNC--1.0)-D32F2F)](LICENSE)

**简体中文** · [English](README_EN.md)

[下载安装包](https://github.com/paperlark/gpu-share-manager/releases/latest) · [借用人用法](#我是借用人2-步连卡) · [机主用法](#我是机主3-步借卡) · [纯 CLI 用法](#纯命令行-cliwindows--linux-通用) · [安全说明](#为什么放心借)

</div>

---

## 简介

一款面向课题组与个人的 **零 root 跨平台（Windows + Linux）GPU 临时共享工具**。支持 **Windows / Linux 双向完全互通**：既可以装在 Windows/Linux 电脑上中转多台远程 GPU 服务器，也可以**直接装在 Linux GPU 宿主机本机**免中转外借（同时提供图形界面与纯 CLI，数据全放便携 `data/`，Windows 不写 C 盘、Linux 无需 root）。

**与常见方案的不同：**
- **对比普通 SSH / Tailscale SSH / frp**：它们只解决“连得上”，管不住偷看文件、误占别卡和过期不退；本工具在**无需服务器 root、不改系统 sshd** 的前提下，通过 `bubblewrap` + `systemd --user` 实现**独立目录隔离、`/dev/nvidia<N>` 设备级硬分卡**（支持运行中动态加/去卡）与**到期/撤销强杀进程树**。
- **对比 Docker / Slurm / K8s**：无需管理员权限与重型集群运维，零公网端口，普通学生/研究者 1 分钟即可上手，Linux 宿主机还可本机直跑免中转。
- **对比手动配密钥**：单向发送默认 AEAD 加密连接码，**Windows 与 Linux 端 100% 通用**；同时支持 **内置 EasyTier（免装零账号·国内快）**、**Tailscale（事前强锁单机）** 与 **局域网直连** 三种通道，借用人点一下（或一条 CLI 命令）即可直连原生终端与 **VS Code Remote-SSH**，并内置双端实时显卡监控与按目录精准清理。

---

## 下载安装（Windows & Linux 双平台）

前往 [Releases 页面](https://github.com/paperlark/gpu-share-manager/releases/latest) 按系统下载（同时提供 `SHA256SUMS.txt` 校验）：

### Windows（桌面图形端 + `gpu-share` CLI + 内置 EasyTier）
1. 下载 **`GPUShareManager-Setup-v1.0.0.exe`**，双击安装到任意非 C 盘目录（如 `D:\GPUShareManager`）。
2. 内置便携 Python 3.12 与 **EasyTier 免 root 跨网引擎**（免装任何外部运行环境），安装时默认自动把 `gpu-share` 加入当前用户 `PATH`（免管理员权限），覆盖升级自动保留 `data\`；卸载运行目录内 `uninstall.exe` 或系统「应用和功能」，自动清理 `PATH` 与快捷方式并默认保留 `data\`。

### Linux（`gpu-share` CLI + 本地安全 Web 界面 + `systemd --user` 后台服务）
1. 下载 **`gpu-share-manager-linux-v1.0.0.tar.gz`**（免 root 运行，安装脚本会自动补齐缺失依赖与对应架构的 EasyTier 组件）：
   ```bash
   tar -xzf gpu-share-manager-linux-v1.0.0.tar.gz
   cd gpu-share-manager-linux-v1.0.0
   ./install.sh                  # 自动补齐环境、配置 PATH、准备 EasyTier 与 systemd --user
   ```
2. 桌面环境可从应用菜单直接打开或运行 `gpu-share web`；无桌面 GPU 服务器可直接纯 CLI 操作，或 `ssh -L 24088:127.0.0.1:24088 <服务器>` 后在本地浏览器管理。卸载运行 `~/.local/share/gpu-share-manager/uninstall.sh`（自动移除写入的 `PATH` 块并默认保留 `data/`，加 `--purge-data` 彻底清空）。

> **平台说明**：Windows 与 Linux 两端生成的连接码完全互通。Linux 版可直接共享本机 GPU；Windows 版用于中转共享远程 Linux GPU 或作为借用端连卡（不保证原生 Windows 本机 GPU 隔离外借）。

---

## 两种跨网方式怎么选？（+ 局域网直连）

| 连接方式 | 借用人前置准备 | 单设备限制 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **方式 A · 内置 EasyTier（推荐）** | **零准备**（免账号、免装组网软件、免管理员权限） | **默认「首次连上自动锁单机」**（防止转借多人共用；也可取消勾选或随时重置绑定） | 国内跨网、不想折腾注册/分享、担心 Tailscale 走海外中转偏慢（内置国内公益节点测速 + 支持填自建国内中转服务器） |
| **方式 B · Tailscale 跨网** | 双方装 [Tailscale](https://tailscale.com/download) 并首次接受 `Share...` 链接 | **事前强锁单机**（发码前就锁死对方电脑 ID） | 已有 Tailscale、双方可 P2P 直连且需要发码前就严格锁定设备 |
| **方式 C · 局域网直连** | **零准备**（免装任何组网软件） | 可选限制对方内网 IP | 同校园网 / 实验室 / 已有内网 VPN，零中转跑满内网带宽 |

> **提示**：无论选哪种方式，若采用中转模式连接远程 GPU 服务器，**远程 GPU 服务器本身均无需安装 EasyTier 或 Tailscale**。

---

## 我是借用人（2 步连卡）

1. **前置确认**：
   - **EasyTier / 局域网连接码**：**什么额外软件都不用装**，直接看第 2 步！
   - **Tailscale 连接码**：首次跨网先装 [Tailscale](https://tailscale.com/download) 并点开机主发来的分享链接点 `Accept invite`（同人再借无需重复）。
2. **一键连卡**（Windows / Linux 均适用）：
   - **图形界面**：复制机主发来的连接码 → 打开 **「我要连卡」** → 点 **「从剪贴板一键导入」** → 直接点终端或 **VS Code Remote-SSH** 连接；
   - **纯命令行**：`gpu-share import "GPU-KEY-V1:..." --test`，然后直接 `ssh <别名>`。

---

## 我是机主（3 步借卡）

1. **添加 GPU 主机**：
   - **装在 Linux GPU 宿主机本机**：在「主机管理」点 **「+ 添加本机 Linux GPU 宿主」**（或 CLI 运行 `gpu-share host add-local`），免配 SSH、零中转直连；
   - **装在 Windows / Linux 中转电脑**：点 **「主机管理」→「一键扫描 SSH」** 导入远程 Linux 服务器。
2. **选择连接方式**：
   - **选 EasyTier 跨网（最省事）**：不用做任何前置配置，直接进入第 3 步；自动测速国内公益节点（也可点「自定义中转」填自己的国内 VPS `tcp://IP:11010`），默认勾选 **「首次连上自动锁单机」**。
   - **选 Tailscale 跨网（事前锁单机）**：首次外借打开 [Tailscale 设备控制台](https://login.tailscale.com/admin/machines)，找到本机点 `...` → `Share...` 发给对方接受即可（自用同账号跳过）。
   - **选局域网直连**：直接选本机内网 IP。
3. **发连接码**：点 **「+ 新建授权」**（或 `gpu-share grant`），选卡号、通道和时长，把自动生成的加密连接码发给对方即可。

**使用期间可随时管理：**
- **调卡 & 延期 & 换设备**：运行中随时动态加卡/去卡、延长时长；EasyTier 锁单机模式下若借用人换电脑，点 **「重置设备绑定」** 即可（也可随时开关单机锁）。
- **显卡监控**：双端均内置实时显卡监控（算力/显存/温度/进程/趋势曲线），无需部署外部 `report.html`。
- **目录清理**：首次连接才建目录；到期/停止保留文件，撤销删除或在「文件管理」按目录单独清理。

---

## 纯命令行 CLI（Windows & Linux 通用）

```bash
# 查看状态与打开本地安全 Web 界面
gpu-share status
gpu-share web                          # 无桌面服务器可加 --no-browser

# 机主：添加本机 Linux GPU / 扫描远程 SSH / 开通授权 / 实时管理
gpu-share host add-local               # [Linux] 一键把本机 GPU 加入共享
gpu-share host scan                    # 扫描本机 SSH 与 VS Code 配置
gpu-share easytier relays --refresh    # 查看并测速国内公益 / 自定义 EasyTier 中转节点
gpu-share easytier set-relay tcp://你的IP:11010   # 可选：配置自己的私有中转（--clear 恢复公益节点）
gpu-share grant --host mygpu --gpus 0 --easytier --minutes 120 --who 张三        # EasyTier 免装跨网（默认锁单机；加 --no-lock-device 不锁）
gpu-share grant --host mygpu --gpus 0 --peer 100.x.x.x --minutes 120 --who 张三  # Tailscale 事前锁单机
gpu-share grant --host mygpu --gpus 0,1 --lan 192.168.1.10 --unlimited --who 实验室
gpu-share list --active
gpu-share gpus gpu-lease-xxxx 0,1      # 动态调整显卡
gpu-share extend gpu-lease-xxxx --minutes 60
gpu-share easytier unbind gpu-lease-xxxx         # 重置某条 EasyTier 授权的单设备绑定
gpu-share revoke gpu-lease-xxxx        # 撤销并保留目录（加 --purge 连目录彻底删除）
gpu-share monitor --host mygpu --watch 3

# 借用人：一键导入任意连接码（EasyTier / Tailscale / 局域网通用）
gpu-share import "GPU-KEY-V1:..." --test
gpu-share links
gpu-share monitor --link gpu-mygpu
```

> 所有命令均支持 `--json` 输出与 `--data-dir <路径>`，方便脚本自动化。

---

## 为什么放心借？

- **文件全隔离**：基于 Linux `bubblewrap` 零 root 沙箱，对方只能读写本次授权的独立目录，完全看不到机主原有代码、数据和 `.ssh`。
- **硬件级分卡**：沙箱内只映射选中的 `/dev/nvidia<N>`，没分配的卡对方根本看不到，不会抢卡。
- **到期自动收回**：独立的 `systemd --user` 看门狗计时，到期、撤销或中转断开后立即终止整个进程树，不留后台残留。
- **本地与传输双重加固**：不开放公网 SSH；连接码经 ChaCha20-Poly1305 AEAD 加密防篡改；EasyTier 模式为每次授权分配独立随机房间、严格端口白名单与默认单机锁（公益节点仅见密文，无法窥探内容），Tailscale 模式强绑定来源设备 ID；本地 Web 界面仅监听 `127.0.0.1` 并强制随机令牌 + `HttpOnly/SameSite=Strict` + Host/Origin 校验。

---

<details>
<summary>架构原理、详细文档与源码构建（开发者查看）</summary>

### 架构速览

```text
借用人 (Windows / Linux · 图形界面或 gpu-share CLI · 终端 / VS Code Remote-SSH)
   │  Tailscale 校验来源 IP / 局域网直连（同一套 GPU-KEY-V1 连接码全平台通用）
   ▼
机主端 (Windows 桌面/CLI 或 Linux 守护进程/Web UI/CLI，数据全在 data/)
   ├─ [中转模式] 经机主 SSH 隧道 (-W 127.0.0.1:<临时端口>) 连往多台远程 Linux GPU 机
   └─ [Linux 本机宿主模式] 免 SSH 跳板，直连本机 127.0.0.1:<临时端口>
   ▼
Linux GPU 宿主机 (零 root，不改系统 sshd)
   └─ systemd --user 临时服务 + bubblewrap 沙箱
      ├─ 仅映射授权 GPU (/dev/nvidia<N>) 与独立工作目录
      ├─ 仅放行本机回环转发 (127.0.0.1)，禁内网跳板与反向转发
      └─ 到期 / 撤销自动销毁整个 cgroup 进程树
```

### 详细文档

- [00 快速上手与便携迁移](docs/00%20%E5%BF%AB%E9%80%9F%E4%B8%8A%E6%89%8B%E4%B8%8E%E4%BE%BF%E6%90%BA%E8%BF%81%E7%A7%BB.md)
- [01 机主教程｜添加主机、分享显卡与目录管理](docs/01%20%E8%87%AA%E7%94%A8%E6%95%99%E7%A8%8B%EF%BD%9C%E5%9C%A8%E5%AE%B6%E8%BF%9E%E6%8E%A5%E5%92%8C%E7%BB%99%E5%88%AB%E4%BA%BA%E5%BC%80%E9%80%9A.md)
- [02 借用人教程｜2 步一键导入连上远程 GPU](docs/02%20%E4%BB%96%E7%94%A8%E6%95%99%E7%A8%8B%EF%BD%9C%E5%8F%91%E7%BB%99%E5%80%9F%E7%94%A8%E4%BA%BA%E5%92%8C%E4%BB%96%E7%9A%84AI.md)
- [03 架构与安全设计说明](docs/03%20%E7%BB%84%E5%86%85%E5%A4%9A%E6%9C%BA%E5%85%B1%E4%BA%AB%E8%AE%BE%E8%AE%A1.md)

### 从源码构建

仅需 Windows 10/11 自带 `.NET Framework 4.x`（`csc.exe`）与 Python 3，零第三方编译依赖：

```powershell
# 一键编译 Windows 主程序、Windows Setup.exe、Linux .tar.gz、manifest.json 与 SHA256SUMS.txt
powershell -ExecutionPolicy Bypass -File installer\build_setup.ps1 -Version 1.0.0
```

</details>

---

## License

[MIT + No Claude (MITNC-1.0)](LICENSE)
