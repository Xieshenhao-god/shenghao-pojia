#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生蚝破甲 macOS 版 · 构建脚本（跨平台可跑：Windows 上也能产出可运行 .app 包）

为什么能在 Windows 上构建：
  macOS 版采用「.app 外壳 + 随包 Python 源码」结构：.app/Contents/MacOS/生蚝破甲 是
  bash 启动器，用系统自带 python3（macOS Command Line Tools）运行 Resources/app 内的
  shenghao_mac.py。所有 python 源码、注入文本（personas.json）、技能库（skills-pack.zip）、
  版本号/更新日志/Ed25519 公钥都与 Windows 版同一份真源，内容逐字节一致。

用法：
    python macos/build_mac.py            # 生成 .app + zip + update-mac.json（签名）
    python macos/build_mac.py --native   # 仅 macOS：用 PyInstaller 打出内嵌解释器的 .app

产物（dist/）：
    dist/mac/<ver>/生蚝破甲.app
    dist/ShengHaoPojia-v<ver>-mac.zip
    dist/update-mac.json            （Ed25519 签名，客户端 mac_updater 验签）
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import updater  # noqa: E402

APP_NAME = "生蚝破甲"
BUNDLE_ID = "com.shenghao.pojia"
DIST = os.path.join(ROOT, "dist")
MAC_DIST = os.path.join(DIST, "mac")


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 图标：由 shenghao_logo.png 生成 macOS 多尺寸 AppIcon.icns（纯 PIL 拼 ICNS 容器）
# ---------------------------------------------------------------------------
_ICNS_TYPES = [
    (b"icp4", 16), (b"icp5", 32), (b"icp6", 64),
    (b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024),
    (b"ic11", 32), (b"ic12", 64), (b"ic13", 256), (b"ic14", 512),
]


def make_icns(logo_png, out_icns):
    try:
        from PIL import Image
    except Exception as e:
        print("[icon] PIL 不可用，跳过图标生成：%s" % e)
        return False
    if not os.path.isfile(logo_png):
        print("[icon] 未找到 logo：%s" % logo_png)
        return False
    img = Image.open(logo_png).convert("RGBA")
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    entries = []
    for code, size in _ICNS_TYPES:
        buf = io.BytesIO()
        img.resize((size, size), Image.LANCZOS).save(buf, format="PNG")
        data = buf.getvalue()
        entries.append(code + (len(data) + 8).to_bytes(4, "big") + data)
    body = b"".join(entries)
    with open(out_icns, "wb") as f:
        f.write(b"icns" + (len(body) + 8).to_bytes(4, "big") + body)
    return True


# ---------------------------------------------------------------------------
# .app 外壳
# ---------------------------------------------------------------------------
INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>{name}</string>
    <key>CFBundleDisplayName</key><string>{name}</string>
    <key>CFBundleIdentifier</key><string>{bid}</string>
    <key>CFBundleVersion</key><string>{ver}</string>
    <key>CFBundleShortVersionString</key><string>{ver}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleExecutable</key><string>{name}</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
"""

LAUNCHER = """#!/bin/bash
# 生蚝破甲 macOS 启动器
set -u
CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
APP="$CONTENTS/Resources/app"
find_python() {
  local c
  for c in /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 "$HOME/.pyenv/shims/python3"; do
    if [ -x "$c" ]; then
      if [ "${1:-}" = "tk" ]; then
        "$c" -c "import tkinter" >/dev/null 2>&1 && { echo "$c"; return 0; }
      else
        "$c" -c "import sys; assert sys.version_info >= (3, 8)" >/dev/null 2>&1 && { echo "$c"; return 0; }
      fi
    fi
  done
  command -v python3 2>/dev/null && return 0
  return 1
}
if [ "$#" -gt 0 ]; then
  PY="$(find_python cli || true)"
else
  PY="$(find_python tk || true)"
  [ -z "$PY" ] && PY="$(find_python cli || true)"
fi
if [ -z "$PY" ]; then
  osascript -e 'display dialog "未找到 python3。请先在终端执行：xcode-select --install" buttons {"好"} default button 1 with icon caution' >/dev/null 2>&1 || true
  echo "未找到 python3，请安装 macOS Command Line Tools: xcode-select --install" >&2
  exit 1
fi
export SHENGHAO_APP_ROOT="$APP"
exec "$PY" "$APP/macos/shenghao_mac.py" "$@"
"""


def _copy_tree(src, dst, ignore=None):
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=ignore or (lambda d, names: [n for n in names if n == "__pycache__" or n.endswith(".pyc")]))


def build_app_shell(ver):
    """生成 .app 外壳（源码随包）。返回 .app 路径。"""
    app = os.path.join(MAC_DIST, ver, APP_NAME + ".app")
    if os.path.isdir(app):
        shutil.rmtree(app)
    contents = os.path.join(app, "Contents")
    macos_dir = os.path.join(contents, "MacOS")
    res = os.path.join(contents, "Resources")
    app_res = os.path.join(res, "app")
    os.makedirs(macos_dir, exist_ok=True)
    os.makedirs(os.path.join(app_res, "macos"), exist_ok=True)

    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8", newline="\n") as f:
        f.write(INFO_PLIST.format(name=APP_NAME, bid=BUNDLE_ID, ver=ver))

    launcher = os.path.join(macos_dir, APP_NAME)
    with open(launcher, "w", encoding="utf-8", newline="\n") as f:
        f.write(LAUNCHER)
    try:
        os.chmod(launcher, 0o755)
    except OSError:
        pass

    # 图标
    make_icns(os.path.join(ROOT, "shenghao_logo.png"), os.path.join(res, "AppIcon.icns"))

    # Windows 版同源文件
    shutil.copy2(os.path.join(ROOT, "updater.py"), os.path.join(app_res, "updater.py"))
    rules = os.path.join(ROOT, "pojia-rules.json")
    if os.path.isfile(rules):
        shutil.copy2(rules, os.path.join(app_res, "pojia-rules.json"))
    skills = os.path.join(ROOT, "skills-pack.zip")
    logo = os.path.join(ROOT, "shenghao_logo.png")
    if os.path.isfile(logo):
        shutil.copy2(logo, os.path.join(res, "shenghao_logo.png"))

    # macos 源码
    for name in ("mac_engine.py", "mac_updater.py", "guard_mac.py", "shenghao_mac.py", "extract_content.py", "build_mac.py"):
        src = os.path.join(HERE, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(app_res, "macos", name))
    # 资源
    os.makedirs(os.path.join(app_res, "macos", "assets"), exist_ok=True)
    shutil.copy2(os.path.join(HERE, "assets", "personas.json"), os.path.join(app_res, "macos", "assets", "personas.json"))
    if os.path.isfile(rules):
        shutil.copy2(rules, os.path.join(app_res, "macos", "assets", "pojia-rules.json"))
    if os.path.isfile(skills):
        shutil.copy2(skills, os.path.join(app_res, "macos", "assets", "skills-pack.zip"))

    with open(os.path.join(res, "VERSION"), "w", encoding="utf-8", newline="\n") as f:
        f.write(ver + "\n")
    return app


# ---------------------------------------------------------------------------
# zip 打包（保留可执行位，macOS 解压后 .app 可直接运行）
# ---------------------------------------------------------------------------
def zip_app(app_path, out_zip):
    if os.path.isfile(out_zip):
        os.remove(out_zip)
    base_parent = os.path.dirname(app_path)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, dirs, files in os.walk(app_path):
            dirs.sort()
            files.sort()
            rel_root = os.path.relpath(root, base_parent).replace("\\", "/")
            # 目录项
            zi = zipfile.ZipInfo(rel_root + "/")
            zi.external_attr = (0o040755 << 16) | 0x10
            zi.date_time = (2027, 1, 1, 0, 0, 0)
            z.writestr(zi, b"")
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, base_parent).replace("\\", "/")
                zi = zipfile.ZipInfo.from_file(full, rel)
                if fn == APP_NAME and "/Contents/MacOS/" in ("/" + rel):
                    zi.external_attr = (0o100755 << 16)
                elif fn.endswith((".sh", ".command")) or "/MacOS/" in ("/" + rel):
                    zi.external_attr = (0o100755 << 16)
                else:
                    zi.external_attr = (0o100644 << 16)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.date_time = (2027, 1, 1, 0, 0, 0)
                with open(full, "rb") as f:
                    z.writestr(zi, f.read())
    return out_zip


# ---------------------------------------------------------------------------
# update-mac.json
# ---------------------------------------------------------------------------
def _notes_for(ver):
    for item in updater.LOCAL_CHANGELOG:
        if item.get("version") == ver:
            title = item.get("title", "")
            changes = "；".join(item.get("changes", [])[:3])
            return ("%s：%s" % (title, changes)).strip("：")
    return ""


def generate_update_mac_json(ver, zip_path):
    import publish_release as PR
    manifest = {
        "platform": "macos",
        "arch": "universal",
        "version": ver,
        "date": time.strftime("%Y-%m-%d"),
        "url": "https://shenhaox.com/downloads/ShengHaoPojia-v%s-mac.zip" % ver,
        "md5": _md5(zip_path),
        "sha256": _sha256(zip_path),
        "size_bytes": os.path.getsize(zip_path),
        "notes": _notes_for(ver),
        "force": False,
        "min_os": "macOS 11.0 (Big Sur) 及以上，需系统自带 python3（xcode-select --install）",
        "changelog": updater.LOCAL_CHANGELOG,
    }
    manifest = PR.sign_manifest(manifest)
    out = os.path.join(DIST, "update-mac.json")
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, out)
    # 清单自检（与客户端同一套验签）
    st, err = updater.verify_manifest_signature(manifest)
    if st != "valid":
        raise SystemExit("update-mac.json 验签自检失败: %s %s" % (st, err))
    print("[清单] 已生成:", out, "| sig:", st)
    print("       zip: %d bytes (%.1f MB) MD5=%s SHA256=%s" % (manifest["size_bytes"], manifest["size_bytes"] / 1048576.0, manifest["md5"], manifest["sha256"]))
    return out, manifest


def build(ver=None):
    ver = ver or updater.APP_VERSION
    os.makedirs(MAC_DIST, exist_ok=True)
    print("=== 构建生蚝破甲 macOS v%s ===" % ver)
    app = build_app_shell(ver)
    print("[app] 已生成:", app)
    out_zip = os.path.join(DIST, "ShengHaoPojia-v%s-mac.zip" % ver)
    zip_app(app, out_zip)
    print("[zip] 已生成:", out_zip, "(%.1f MB)" % (os.path.getsize(out_zip) / 1048576.0))
    json_path, manifest = generate_update_mac_json(ver, out_zip)
    return {
        "version": ver,
        "app": app,
        "zip": out_zip,
        "json": json_path,
        "manifest": manifest,
    }


def main():
    ap = argparse.ArgumentParser(description="构建生蚝破甲 macOS 版")
    ap.add_argument("--native", action="store_true", help="仅 macOS：用 PyInstaller 生成内嵌 Python 的原生 .app")
    args = ap.parse_args()
    if args.native:
        if sys.platform != "darwin":
            sys.exit("--native 只能在 macOS 上执行")
        print("[native] 使用 PyInstaller 构建原生 .app ...")
        # 原生构建：把同一份 macos 源码打成单 .app，资源从 _MEIPASS 读取
        cmd = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
            "--name", APP_NAME, "--osx-bundle-identifier", BUNDLE_ID,
            "--hidden-import", "tkinter",
            "--add-data", os.path.join("macos", "assets") + os.pathsep + os.path.join("macos", "assets"),
            "--add-data", "updater.py" + os.pathsep + ".",
            "--add-data", "pojia-rules.json" + os.pathsep + ".",
            "--add-data", "skills-pack.zip" + os.pathsep + ".",
            "--paths", ".",
            os.path.join("macos", "shenghao_mac.py"),
        ]
        subprocess.run(cmd, cwd=ROOT, check=True)
        ver = updater.APP_VERSION
        app_src = os.path.join(DIST, APP_NAME + ".app")
        app_dst = os.path.join(MAC_DIST, ver, APP_NAME + ".app")
        if os.path.isdir(app_dst):
            shutil.rmtree(app_dst)
        os.makedirs(os.path.dirname(app_dst), exist_ok=True)
        shutil.copytree(app_src, app_dst, symlinks=True)
        out_zip = os.path.join(DIST, "ShengHaoPojia-v%s-mac.zip" % ver)
        zip_app(app_dst, out_zip)
        json_path, manifest = generate_update_mac_json(ver, out_zip)
        print("[native] 完成:", out_zip)
        return
    build()


if __name__ == "__main__":
    main()
