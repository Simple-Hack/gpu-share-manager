<div align="center">

# GPU Share Manager

[![Download](https://img.shields.io/github/v/release/paperlark/gpu-share-manager?color=2672E4&label=Download)](https://github.com/paperlark/gpu-share-manager/releases/latest)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6)]()
[![Linux](https://img.shields.io/badge/Linux-Desktop%20%2F%20Server%20%2F%20CLI-156B3D)]()
[![License](https://img.shields.io/badge/License-MIT%20%2B%20No%20Claude%20(MITNC--1.0)-D32F2F)](LICENSE)

[简体中文](README.md) · **English**

[Download](https://github.com/paperlark/gpu-share-manager/releases/latest) · [For Borrowers](#for-borrowers-2-steps) · [For Providers](#for-providers-3-steps) · [CLI Usage](#cli-usage-windows--linux) · [Security](#why-it-is-safe-to-share)

</div>

---

## Overview

A **zero-root cross-platform (Windows + Linux) tool** for safely lending or self-using Linux GPUs (RTX 4090 / A800 / H100, etc.) over **built-in EasyTier (zero-account, rootless)**, **Tailscale**, or **LAN Direct**. Supports **full Windows ↔ Linux interoperability**: run it on a Windows/Linux laptop as a multi-host relay, or install it **directly on a Linux GPU host with zero relay hop**—complete with native desktop / local Web UI, full-featured `gpu-share` CLI, and portable `data/` storage (no C-drive writes on Windows, no root on Linux).

**How it differs from similar tools:**
- **vs. Plain SSH / Tailscale SSH / frp**: Those only solve connectivity, leaving host files, unassigned GPUs, and lingering jobs exposed. Without needing server root or touching system `sshd`, GPU Share Manager uses `bubblewrap` and `systemd --user` to enforce **filesystem isolation**, **device-level `/dev/nvidia<N>` GPU isolation** (with live GPU add/remove), and **hard cgroup termination on expiry or revocation**.
- **vs. Docker / Slurm / Kubernetes**: No admin privileges, no cluster maintenance, and no public ports—ready in a minute on any ordinary lab Linux account, with direct local-host sharing on Linux.
- **vs. Manual key exchange**: One-way AEAD-encrypted connection codes work identically across **Windows and Linux**. Borrowers connect via native terminal or **VS Code Remote-SSH** in one click or one CLI command, with built-in live GPU monitoring on both sides and per-directory cleanup.

---

## Installation (Windows & Linux)

Download the package for your OS from the [Releases page](https://github.com/paperlark/gpu-share-manager/releases/latest) (`SHA256SUMS.txt` included for verification):

### Windows (Native Desktop App + `gpu-share` CLI + Built-in EasyTier)
1. Download **`GPUShareManager-Setup-v1.0.0.exe`** and install it to any non-C drive folder (e.g., `D:\GPUShareManager`).
2. Bundles portable Python 3.12 and the rootless **EasyTier** engine (zero external runtime needed), and automatically adds `gpu-share` to the current user's `PATH` (no admin rights required). Re-running the installer preserves `data\`. To uninstall, run `uninstall.exe` or use Windows **Installed Apps**—it cleanly removes `PATH`, shortcuts, and binaries while keeping `data\` by default.

### Linux (`gpu-share` CLI + Local Secure Web UI + `systemd --user` Daemon)
1. Download **`gpu-share-manager-linux-v1.0.0.tar.gz`** (runs rootless; `./install.sh` automatically installs missing system dependencies and fetches the matching `x86_64`/`aarch64` EasyTier binary):
   ```bash
   tar -xzf gpu-share-manager-linux-v1.0.0.tar.gz
   cd gpu-share-manager-linux-v1.0.0
   ./install.sh                  # Auto-installs deps, configures PATH, prepares EasyTier & systemd --user
   ```
2. On desktop Linux, launch from the app menu or run `gpu-share web`; on headless GPU servers, manage via CLI directly or forward `ssh -L 24088:127.0.0.1:24088 <server>` to use the local Web UI. To uninstall, run `~/.local/share/gpu-share-manager/uninstall.sh` (automatically removes the managed `PATH` block and keeps `data/` unless `--purge-data` is passed).

> **Platform note**: Connection codes are 100% interoperable between Windows and Linux. The Linux build can share its own local GPUs directly; the Windows build acts as a multi-host relay for remote Linux GPU machines or as a borrower client (native Windows local GPU sharing is not guaranteed).

---

## Choosing a Network Mode

| Mode | Borrower Prerequisite | Single-Device Enforcement | Best For |
| :--- | :--- | :--- | :--- |
| **Mode A · Built-in EasyTier (Recommended)** | **Zero setup** (no account, no VPN install, no admin/root) | **Lock-on-first-connect (TOFU) by default**—locks to the borrower's first machine and blocks/alerts on a 2nd device (toggleable & resettable live) | Fast cross-network access with automatic community relay probing + optional self-hosted relay (`tcp://IP:11010`), without asking borrowers to register or install anything |
| **Mode B · Tailscale** | Both sides install [Tailscale](https://tailscale.com/download) & accept a `Share...` invite once | **Pre-locked before issuing code** to the exact Tailscale Node ID + IP | Strict pre-issuance device locking when both sides already use Tailscale with direct P2P |
| **Mode C · LAN Direct** | **Zero setup** | Optional source LAN IP restriction | Same campus/lab network or existing VPN at full LAN speed |

> **Note**: In relay mode, **remote GPU servers never need EasyTier or Tailscale installed**.

---

## For Borrowers (2 Steps)

1. **Network check**:
   - **EasyTier or LAN code**: **Nothing extra to install**—go straight to Step 2.
   - **Tailscale code**: On first cross-network use, install [Tailscale](https://tailscale.com/download) and click `Accept invite` on the provider's share link.
2. **Connect in one step** (Windows & Linux):
   - **GUI**: Copy the connection code → open **Connect GPU** → one-click import → connect with terminal or **VS Code Remote-SSH**.
   - **CLI**: Run `gpu-share import "GPU-KEY-V1:..." --test`, then `ssh <alias>`.

---

## For Providers (3 Steps)

1. **Add GPU hosts**:
   - **Running directly on a Linux GPU host**: Click **Add Local Linux GPU Host** in Host Management (or run `gpu-share host add-local`) for zero-SSH-hop direct sharing.
   - **Running on a Windows/Linux relay**: Click **One-Click SSH Scan** (or `gpu-share host scan`) to import remote Linux GPU servers.
2. **Pick a network mode**:
   - **EasyTier (zero-setup)**: No pre-sharing required—auto-probes fastest community relays (or set your own `tcp://IP:11010` private relay), with single-device lock enabled by default.
   - **Tailscale (pre-locked)**: On first external share, open the [Tailscale Machines Console](https://login.tailscale.com/admin/machines), click `...` → `Share...` on your machine, and send the invite link.
   - **LAN Direct**: Pick your local private IPv4 interface.
3. **Send connection code**: Click **New Grant** (or run `gpu-share grant`), pick GPU indices, mode, and duration, then send the generated encrypted code.

**Live management during a session:**
- **Live GPU adjustment, extension & device unbinding**: Add/remove GPUs on the fly, extend expiry, or reset/toggle single-device lock for EasyTier grants.
- **Built-in GPU monitoring**: Real-time utilization, VRAM, temperature, active processes, and trend charts on both provider and borrower sides—no external `report.html` required.
- **Lazy workspace & cleanup**: Directories are created only on first login; expiry/stop preserves files, while revocation or File Manager lets you delete per directory.

---

## CLI Usage (Windows & Linux)

```bash
# Check status and launch the secure local Web UI
gpu-share status
gpu-share web                          # Add --no-browser on headless servers

# Provider: register local Linux GPUs / scan remote SSH / grant / manage live
gpu-share host add-local               # [Linux] Share local GPUs directly (zero relay hop)
gpu-share host scan                    # Scan local SSH & VS Code Remote-SSH configs
gpu-share easytier relays --refresh    # Probe community & custom EasyTier relay latency
gpu-share easytier set-relay tcp://YOUR_IP:11010   # Optional custom private relay (--clear to reset)
gpu-share grant --host mygpu --gpus 0 --easytier --minutes 120 --who alice       # EasyTier zero-install (locks 1st device by default; --no-lock-device to allow multi-device)
gpu-share grant --host mygpu --gpus 0 --peer 100.x.x.x --minutes 120 --who alice # Tailscale pre-locked
gpu-share grant --host mygpu --gpus 0,1 --lan 192.168.1.10 --unlimited --who lab
gpu-share list --active
gpu-share gpus gpu-lease-xxxx 0,1      # Live GPU add/remove
gpu-share extend gpu-lease-xxxx --minutes 60
gpu-share easytier unbind gpu-lease-xxxx         # Reset EasyTier single-device binding
gpu-share revoke gpu-lease-xxxx        # Revoke & keep files (add --purge to remove workspace)
gpu-share monitor --host mygpu --watch 3

# Borrower: import any connection code (EasyTier / Tailscale / LAN)
gpu-share import "GPU-KEY-V1:..." --test
gpu-share links
gpu-share monitor --link gpu-mygpu
```

> All subcommands accept `--json` and `--data-dir <path>` for scripting and automation.

---

## Why It Is Safe to Share

- **Filesystem isolation**: Powered by rootless Linux `bubblewrap`; borrowers only see their dedicated lease workspace and optional extra dirs—never your code, datasets, or `~/.ssh`.
- **Hardware-level GPU isolation**: Only the assigned `/dev/nvidia<N>` devices are bind-mounted into the sandbox; unassigned GPUs are completely invisible.
- **Automatic process-tree teardown**: An isolated `systemd --user` watchdog destroys the entire cgroup process tree immediately on expiry, revocation, or relay disconnect.
- **Defense in depth**: Zero public SSH ports; connection codes are authenticated and encrypted with RFC 8439 ChaCha20-Poly1305 AEAD; EasyTier mode isolates each lease in its own ephemeral room with port whitelisting and default single-device locking (relays see only end-to-end ciphertext), while Tailscale mode pre-locks source Node ID + IP; the local Web UI listens exclusively on `127.0.0.1` with random token, `HttpOnly; SameSite=Strict` cookies, and Host/Origin CSRF checks.

---

<details>
<summary>Architecture, Detailed Docs & Building from Source</summary>

### Architecture

```text
Borrower (Windows / Linux · GUI or gpu-share CLI · Terminal / VS Code Remote-SSH)
   │  Tailscale source-IP verified / LAN Direct (same GPU-KEY-V1 code across platforms)
   ▼
Provider (Windows Desktop/CLI or Linux Daemon/Web UI/CLI · portable data/)
   ├─ [Relay Mode] Forwarded over provider SSH (-W 127.0.0.1:<ephemeral-port>) to remote Linux GPU hosts
   └─ [Linux Local Host Mode] Direct 127.0.0.1:<ephemeral-port> with zero SSH hop
   ▼
Linux GPU Host (zero root, system sshd untouched)
   └─ systemd --user ephemeral service + bubblewrap sandbox
      ├─ Only authorized GPUs (/dev/nvidia<N>) & isolated workspace mounted
      ├─ Loopback forwarding only (127.0.0.1); LAN pivoting and reverse tunnels blocked
      └─ Entire cgroup process tree terminated on expiry or revocation
```

### Detailed Guides (Chinese)

- [00 Quick Start & Portable Migration](docs/00%20%E5%BF%AB%E9%80%9F%E4%B8%8A%E6%89%8B%E4%B8%8E%E4%BE%BF%E6%90%BA%E8%BF%81%E7%A7%BB.md)
- [01 Provider Guide](docs/01%20%E8%87%AA%E7%94%A8%E6%95%99%E7%A8%8B%EF%BD%9C%E5%9C%A8%E5%AE%B6%E8%BF%9E%E6%8E%A5%E5%92%8C%E7%BB%99%E5%88%AB%E4%BA%BA%E5%BC%80%E9%80%9A.md)
- [02 Borrower Guide](docs/02%20%E4%BB%96%E7%94%A8%E6%95%99%E7%A8%8B%EF%BD%9C%E5%8F%91%E7%BB%99%E5%80%9F%E7%94%A8%E4%BA%BA%E5%92%8C%E4%BB%96%E7%9A%84AI.md)
- [03 Architecture & Security Design](docs/03%20%E7%BB%84%E5%86%85%E5%A4%9A%E6%9C%BA%E5%85%B1%E4%BA%AB%E8%AE%BE%E8%AE%A1.md)

### Build from Source

Requires only built-in Windows 10/11 `.NET Framework 4.x` (`csc.exe`) and Python 3 (zero third-party build dependencies):

```powershell
# Builds Windows app, Windows Setup.exe + uninstall.exe, Linux .tar.gz, manifest.json & SHA256SUMS.txt
powershell -ExecutionPolicy Bypass -File installer\build_setup.ps1 -Version 1.0.0
```

</details>

---

## License

[MIT + No Claude (MITNC-1.0)](LICENSE)
