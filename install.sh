#!/usr/bin/env sh
# GPU Share Manager - Linux one-line installer
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/paperlark/gpu-share-manager/main/install.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/paperlark/gpu-share-manager/main/install.sh | bash -s -- --dir ~/gpu-share
set -eu

REPO="${GPU_SHARE_REPO:-paperlark/gpu-share-manager}"
MIRROR_ENV="${GPU_SHARE_MIRROR:-}"
FALLBACK_MIRRORS="https://cdn.gh-proxy.org/ https://hk.gh-proxy.org/ https://ghproxy.net/"
TMP_DIR=""

cleanup() {
    if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT INT TERM

die() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

download_file() {
    url="$1"
    out="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 1 --connect-timeout 10 -o "$out" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$out" --tries=2 --timeout=10 "$url"
    else
        die "curl or wget is required to download GPU Share Manager."
    fi
}

normalize_mirror() {
    raw="$1"
    case "$raw" in
        https://*)
            printf '%s/' "${raw%/}"
            ;;
        *)
            printf ''
            ;;
    esac
}

download_with_mirrors() {
    direct_url="$1"
    out="$2"
    expected_sha="$3"
    allow_fallback="$4"

    tried=""
    custom=""
    fallbacks_on=1
    case "$(printf '%s' "$MIRROR_ENV" | tr 'A-Z' 'a-z')" in
        none|off|direct|0|false)
            fallbacks_on=0
            ;;
        https://*)
            custom="$(normalize_mirror "$MIRROR_ENV")"
            ;;
    esac

    candidates=""
    if [ -n "$custom" ]; then
        candidates="${custom}${direct_url}"
    fi
    candidates="${candidates}${candidates:+ }${direct_url}"
    if [ "$allow_fallback" = "1" ] && [ "$fallbacks_on" = "1" ]; then
        for m in $FALLBACK_MIRRORS; do
            candidates="${candidates} ${m}${direct_url}"
        done
    fi

    for cand in $candidates; do
        case " $tried " in
            *" $cand "*) continue ;;
        esac
        tried="$tried $cand"
        rm -f "$out"
        if download_file "$cand" "$out" 2>/dev/null; then
            if [ -n "$expected_sha" ]; then
                actual_sha="$(sha256_file "$out")"
                if [ -z "$actual_sha" ] && [ "$cand" != "$direct_url" ]; then
                    rm -f "$out"
                    continue
                fi
                if [ -n "$actual_sha" ] && [ "$actual_sha" != "$expected_sha" ]; then
                    rm -f "$out"
                    continue
                fi
            elif [ "$allow_fallback" = "1" ]; then
                # Manifest download: verify we got valid JSON with a platform url before accepting mirror
                if [ -z "$(parse_manifest_field "$out" "url")" ]; then
                    rm -f "$out"
                    continue
                fi
            fi
            return 0
        fi
    done
    rm -f "$out"
    return 1
}

sha256_file() {
    file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$file" | awk '{print tolower($1)}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$file" | awk '{print tolower($1)}'
    elif command -v openssl >/dev/null 2>&1; then
        openssl dgst -sha256 "$file" | awk '{print tolower($NF)}'
    else
        printf ''
    fi
}

parse_manifest_field() {
    manifest="$1"
    field="$2"
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$manifest" "$field" <<'PYEOF'
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    lin = (data.get("platforms") or {}).get("linux") or {}
    val = lin.get(sys.argv[2]) or ""
    print(str(val).strip())
except Exception:
    pass
PYEOF
        return 0
    fi
    awk -v key="\"$field\"" '
        /"linux"[[:space:]]*:/ { in_lin=1; next }
        in_lin && /\}/ { exit }
        in_lin && index($0, key) {
            line = $0
            gsub(/\r/, "", line)
            sub(/^[^:]*:[[:space:]]*"/, "", line)
            sub(/".*$/, "", line)
            print line
            exit
        }
    ' "$manifest"
}

main() {
    os_name="$(uname -s 2>/dev/null || echo unknown)"
    if [ "$os_name" != "Linux" ]; then
        die "This installer is for Linux (detected: $os_name). On Windows, run install.ps1 in PowerShell."
    fi

    if [ "$(id -u)" -eq 0 ]; then
        die "Please run as a normal Linux user (not root). Missing system packages will use sudo automatically if needed."
    fi

    command -v tar >/dev/null 2>&1 || die "tar is required."
    command -v bash >/dev/null 2>&1 || die "bash is required."
    if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
        die "curl or wget is required."
    fi

    TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/gpu-share-install.XXXXXX")"

    archive_url=""
    expected_sha=""
    version_tag="${GPU_SHARE_VERSION:-}"

    if [ -n "$version_tag" ]; then
        ver="${version_tag#v}"
        ver="${ver#V}"
        archive_url="https://github.com/${REPO}/releases/download/v${ver}/gpu-share-manager-linux-v${ver}.tar.gz"
    else
        manifest_path="$TMP_DIR/manifest.json"
        if ! download_with_mirrors "https://github.com/${REPO}/releases/latest/download/manifest.json" "$manifest_path" "" "1"; then
            download_with_mirrors "https://raw.githubusercontent.com/${REPO}/main/manifest.json" "$manifest_path" "" "1" \
                || die "Failed to fetch release manifest from GitHub. Manual download: https://github.com/${REPO}/releases/latest"
        fi
        archive_url="$(parse_manifest_field "$manifest_path" "url")"
        expected_sha="$(parse_manifest_field "$manifest_path" "sha256" | tr 'A-Z' 'a-z')"
    fi

    case "$archive_url" in
        https://*.tar.gz) ;;
        *) die "Invalid download URL in manifest. Manual download: https://github.com/${REPO}/releases/latest" ;;
    esac

    archive_path="$TMP_DIR/gpu-share-manager-linux.tar.gz"
    printf 'Downloading %s ...\n' "$archive_url"
    allow_asset_mirror=0
    if [ -n "$expected_sha" ]; then
        allow_asset_mirror=1
    fi
    download_with_mirrors "$archive_url" "$archive_path" "$expected_sha" "$allow_asset_mirror" \
        || die "Download or SHA256 verification failed. Manual download: https://github.com/${REPO}/releases/latest"

    extract_dir="$TMP_DIR/extract"
    mkdir -p "$extract_dir"
    tar -xzf "$archive_path" -C "$extract_dir"

    pkg_install="$(find "$extract_dir" -maxdepth 2 -type f -name 'install.sh' | head -n 1)"
    if [ -z "$pkg_install" ] || [ ! -f "$pkg_install" ]; then
        die "Package is missing install.sh."
    fi

    if [ ! -t 0 ] && ( : < /dev/tty ) 2>/dev/null; then
        if [ "$#" -gt 0 ]; then
            bash "$pkg_install" "$@" < /dev/tty
        else
            bash "$pkg_install" < /dev/tty
        fi
    else
        if [ "$#" -gt 0 ]; then
            bash "$pkg_install" "$@"
        else
            bash "$pkg_install"
        fi
    fi
}

main ${1+"$@"}
